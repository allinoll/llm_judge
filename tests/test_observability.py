"""Network-free observability tests on real archives and mock Chat Completions."""

import json
import socket
import unittest
from unittest.mock import patch

import httpx
import requests

from judging.common import ROOT, config_digest
from judging.observations import aggregate, distribution, read_run
from judging.replay import replay_case
from judging.telemetry import provider
from tests import test_harness as helpers

ARCHIVE = ROOT / "runs/kt3-openai-luna-800"


class ObservabilityTest(unittest.TestCase):
    setUp = helpers.HarnessTest.setUp
    cli = helpers.HarnessTest.cli

    def read(self):
        return list(map(json.loads, (self.out / "spans.jsonl").read_bytes().splitlines()))

    def test_parallel_context(self):
        self.cli("run", "--judge", "rubric", "--limit", 10, "--out", self.out)
        spans = self.read()
        roots = {s["trace_id"]: s for s in spans if s["parent_span_id"] is None}
        self.assertEqual(len(roots), 10)
        index = {s["span_id"]: s for s in spans}
        for s in spans:
            self.assertEqual(s["case_id"], roots[s["trace_id"]]["case_id"])
            if s["parent_span_id"]:
                parent = index[s["parent_span_id"]]
                self.assertEqual(parent["trace_id"], s["trace_id"])
                self.assertLessEqual(s["end_ns"], parent["end_ns"])
                if s["name"] == "openai.request":
                    self.assertEqual(parent["name"], "judge." + s["stage"])
                    payload = json.loads(s["input.value"])
                    self.assertNotIn("human_annotations", s["input.value"])
                    self.assertNotIn("consensus", s["input.value"])
                    self.assertEqual(len(payload["messages"]), 3)
                    self.assertIn("cost_usd", s)
                if s["name"] == "response.validate":
                    self.assertEqual(parent["name"], "openai.request")
                    self.assertTrue(s["valid"])
        self.assertEqual(sum(s["name"] == "openai.request" for s in spans), 20)
        self.assertEqual(len({s["case_id"] for s in roots.values()}), 10)

    def test_stream_and_usage(self):
        def stream(request):
            payload = json.loads(request.content)
            self.assertTrue(payload["stream_options"]["include_usage"])
            self.assertTrue(payload["response_format"]["json_schema"]["strict"])
            text = json.dumps(helpers.annotated_verdict(payload))
            chunks = [
                {"choices": [{"delta": v}]}
                for v in ({"role": "assistant"}, {"content": ""}, {"content": text[:8]}, {"content": text[8:]})
            ]
            chunks += [
                {"choices": [{"delta": {}, "finish_reason": "stop"}]},
                {
                    "choices": [],
                    "usage": {
                        "prompt_tokens": 100,
                        "completion_tokens": 37,
                        "completion_tokens_details": {"reasoning_tokens": 17},
                        "prompt_tokens_details": {"cached_tokens": 30},
                    },
                },
            ]
            return httpx.Response(
                200, text="".join("data: " + json.dumps(c) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
            )

        self.assertEqual(
            self.cli("run", "--stream", "--judge", "rubric", "--limit", 1, "--out", self.out, transport=stream), 4
        )
        m, _, rows, _ = read_run(self.out)
        a = aggregate(m, rows)
        self.assertEqual(a["summary"]["Reasoning"], 34)
        self.assertAlmostEqual(a["summary"]["₽"], 82.7937 * 2 * (7 + 0.3 + 18.5) / 1e6)
        self.assertTrue(0 < a["latency"]["TTFT"][0] <= a["latency"]["HTTP"][0] < a["latency"]["E2E"][0])
        self.assertTrue(replay_case(self.out, 1)["matches"])

    def test_retry_and_export_failure(self):
        def repair(request):
            return helpers.chat_response("bad" if len(self.calls) == 1 else "X")

        with patch.object(requests.Session, "post", side_effect=requests.ConnectionError("direct-test")):
            self.cli("run", "--phoenix", "--limit", 1, "--out", self.out, transport=repair)
        self.assertEqual(len(self.calls), 2)
        m, _, rows, _ = read_run(self.out)
        a = aggregate(m, rows)
        self.assertEqual(a["counts"], [2])
        self.assertEqual(a["steps"], [1])
        self.assertEqual(a["summary"]["Повторы"], 1)
        self.assertAlmostEqual(a["summary"]["₽"], 2 * a["summary"]["₽ повторы"])
        self.assertEqual(a["summary"]["Формат"], 0.5)
        self.assertEqual(a["rates"]["Повторы"], 0.5)
        spans = self.read()
        self.assertTrue(any(s["name"] == "export.error" for s in spans))
        requests_log = [s for s in spans if s["name"] == "openai.request"]
        self.assertEqual(requests_log[1]["retry_of"], 1)
        self.assertEqual(requests_log[1]["retry_reason"], "PARSING_ERROR")
        self.assertNotIn("direct-test", self.stderr.getvalue())
        self.assertTrue(replay_case(self.out, 1)["matches"])

    def test_recovery(self):
        args = ("run", "--limit", 1, "--out", self.out)
        self.cli(*args, transport=lambda req: httpx.Response(503, json={"error": {"code": "SERVICE_UNAVAILABLE"}}))
        self.cli(*args, "--resume")
        events = self.read()
        self.assertEqual(len({s["trace_id"] for s in events}), 1)
        self.assertIn("judge.resume", [s["name"] for s in events])
        self.assertTrue(replay_case(self.out, 1)["matches"])

    def test_no_secret(self):
        def leak(request):
            message = "Cookie: opaque-value Authorization: Bearer direct-test"
            payload = helpers.chat_response(message, model=message).json()
            payload["usage"]["private"] = message
            return httpx.Response(200, json=payload, headers={"Set-Cookie": "opaque-value"})

        self.cli("run", "--limit", 1, "--out", self.out, transport=leak)
        for file in self.out.rglob("*"):
            if file.is_file():
                for word in (b"opaque-value", b"direct-test", b"Authorization", b"Cookie"):
                    self.assertNotIn(word, file.read_bytes(), file.name)

    def test_replay_does_not_trust_final(self):
        self.cli("run", "--limit", 1, "--out", self.out)
        path = self.out / "attempts/001.json"
        cp = json.loads(path.read_bytes())
        cp["result"]["winner"] = "tie"
        cp["attempts"][0]["verdict"]["winner"] = "tie"
        path.write_text(json.dumps(cp))
        self.assertFalse(replay_case(self.out, 1)["matches"])

    def test_offline_replay(self):
        with (
            patch.object(socket.socket, "connect", side_effect=AssertionError("network")),
            patch.object(socket, "getaddrinfo", side_effect=AssertionError("DNS")),
        ):
            for path in (ROOT / "runs/reconstructed").glob("*.json"):
                self.assertEqual(replay_case(ARCHIVE / "rubric", int(path.stem)), json.loads(path.read_bytes()))
            self.assertTrue(replay_case(ARCHIVE / "baseline", 1)["matches"])

    def test_archive_sli(self):
        m, _, rows, _ = read_run(ARCHIVE / "rubric")
        a = aggregate(m, rows)
        self.assertAlmostEqual(a["summary"]["₽"], 0.103164725 * 82.7937)
        self.assertEqual(a["summary"]["Без цены"], 1)
        self.assertEqual(a["checks"]["recall"][0], 36 / 37)
        self.assertEqual(a["checks"]["swap"][0], 98 / 135)
        self.assertAlmostEqual(distribution(a["latency"]["HTTP"])["P95"], 6.135, places=3)
        self.assertIsNone(distribution(a["latency"]["E2E"])["P50"])
        self.assertEqual(distribution([0, 10, None])["P95"], 9.5)

    def test_replay_rejects_changed_metadata(self):
        self.cli("run", "--limit", 1, "--out", self.out)
        path = self.out / "manifest.json"
        original = json.loads(path.read_bytes())
        for field, value in (("prompt_sha256", "0" * 64), ("gold", {}), ("workers", 99),
                             ("model", "different-model"), ("sampling", {}), ("version", 99)):
            with self.subTest(field=field):
                changed = {**original, field: value}
                if field == "model":
                    changed["config_sha256"] = config_digest(changed)
                path.write_text(json.dumps(changed))
                with self.assertRaises(ValueError):
                    replay_case(self.out, 1)
        path.write_text(json.dumps(original))
        log = self.out / "attempts/001.json"
        cp = json.loads(log.read_bytes())
        cp["attempts"][0]["model"] = "different-model"
        log.write_text(json.dumps(cp))
        with self.assertRaisesRegex(ValueError, "Модель"):
            replay_case(self.out, 1)

    def test_report_rejects_changed_manifest_before_writing(self):
        self.assertEqual(self.cli("run", "--limit", 1, "--out", self.out), 0)
        path = self.out / "manifest.json"
        saved = {p: p.read_bytes() for p in self.out.iterdir() if p.name in (
            "report.md", "outcome.json", "results.jsonl"
        )}
        original = json.loads(path.read_bytes())
        for field, value in (("gold", {}), ("system_prompt", "changed"), ("workers", 99)):
            with self.subTest(field=field):
                path.write_text(json.dumps({**original, field: value}))
                self.assertEqual(self.cli("report", "--run", self.out), 2)
                for file, data in saved.items():
                    self.assertEqual(file.read_bytes(), data)

    def test_report_preserves_incomplete_in_either_source(self):
        self.assertEqual(self.cli("run", "--limit", 20, "--out", self.out), 0)
        path = self.out / "attempts/001.json"
        saved = path.read_bytes()
        path.write_text(json.dumps({**json.loads(saved), "result": None}))
        for missing in (True, False):
            with self.subTest(missing=missing):
                if not missing:
                    path.write_bytes(saved)
                self.assertEqual(self.cli("report", "--run", self.out), 3)
                outcome = json.loads((self.out / "outcome.json").read_bytes())
                self.assertEqual((outcome["completion"], outcome["quality"]), ("incomplete", "pending"))

    def test_replay_rejects_attempts_after_success_and_over_budget(self):
        self.cli("run", "--limit", 1, "--out", self.out)
        path = self.out / "attempts/001.json"
        cp = json.loads(path.read_bytes())
        first = cp["attempts"][0]
        for n, message in ((2, "Недопустимый переход"), (6, "лимит попыток")):
            with self.subTest(n=n):
                cp["attempts"] = [dict(first, number=i) for i in range(1, n + 1)]
                path.write_text(json.dumps(cp))
                with self.assertRaisesRegex(ValueError, message):
                    replay_case(self.out, 1)

    def test_replay_validates_retry_kind_links_and_effort(self):
        def transport(request):
            return helpers.chat_response("bad") if len(self.calls) == 1 else helpers.response(request)

        self.assertEqual(self.cli("run", "--limit", 1, "--out", self.out, transport=transport), 0)
        path = self.out / "attempts/001.json"
        cp = json.loads(path.read_bytes())
        self.assertTrue(replay_case(self.out, 1)["matches"])
        first, retry = cp["attempts"]
        for change in ({"kind": "network_retry"}, {"retry_of": 2}, {"retry_reason": "NETWORK_ERROR"},
                       {"reasoning_effort": "none"}, None):
            with self.subTest(change=change):
                cp["attempts"] = [first, {**retry, **change}] if change else [first]
                path.write_text(json.dumps(cp))
                with self.assertRaises(ValueError):
                    replay_case(self.out, 1)

    def test_replay_output_retry_uses_recorded_effort(self):
        sdk = provider(self.directory, False)
        try:
            result = replay_case(ROOT / "runs/luna-retry-03/rubric", 8, sdk.get_tracer("test"))
        finally:
            sdk.shutdown()
        self.assertTrue(result["matches"])
        spans = list(map(json.loads, (self.directory / "spans.jsonl").read_bytes().splitlines()))
        efforts = [json.loads(s["input.value"])["reasoning_effort"] for s in spans]
        self.assertEqual(efforts, [a["reasoning_effort"] for a in result["attempts"]])
        self.assertEqual(efforts[-2:], ["low", "none"])

    def test_diagnostic_thresholds_follow_report(self):
        folder = ROOT / "runs/kt4/control-1/diagnostics"
        m, outcome, rows, _ = read_run(folder)
        self.assertEqual(outcome["quality"], "pass")
        data = aggregate(m, rows)
        self.assertEqual(data["summary"]["Coverage"], 0.5)
        self.assertEqual(data["checks"], {"№151": (1, 1, "min"), "№152": (1, 1, "min")})
        rows[1]["model_verdicts"]["swapped"]["scores"]["model_a"]["critical_code"] = None
        self.assertEqual(aggregate(m, rows[1:])["checks"], {"№152": (0, 1, "min")})

    def test_trace_requires_tree_and_recorded_attempts(self):
        self.cli("run", "--judge", "rubric", "--limit", 1, "--out", self.out)
        events = self.read()
        m, _, rows, _ = read_run(self.out)
        self.assertEqual(aggregate(m, rows)["trace_coverage"], 1)
        for missing in ("all_children", "result.persist", "openai.request", "parent", "request_id", "rules.load", "attempt.persist"):
            with self.subTest(missing=missing):
                damaged = [s.copy() for s in events if s["name"] != missing]
                if missing == "all_children":
                    damaged = [s for s in damaged if not s["parent_span_id"]]
                if missing == "parent":
                    damaged[0]["parent_span_id"] = "missing"
                if missing == "request_id":
                    next(s for s in damaged if s["name"] == "openai.request")["number"] = 42
                (self.out / "spans.jsonl").write_text("\n".join(map(json.dumps, damaged)))
                m, _, rows, _ = read_run(self.out)
                self.assertTrue(rows[0]["trace_problem"])
                self.assertIsNone(rows[0]["e2e"])
                self.assertEqual(aggregate(m, rows)["trace_coverage"], 0)
                self.assertEqual(aggregate(m, rows)["summary"]["Вызовы"], 2)

    def test_incomplete_telemetry(self):
        self.cli("run", "--limit", 1, "--out", self.out)
        (self.out / "spans.jsonl").write_text('{"truncated"')
        m, _, rows, broken = read_run(self.out)
        self.assertEqual(broken, 1)
        self.assertIsNone(rows[0]["e2e"])
        self.assertEqual(aggregate(m, rows)["summary"]["Вызовы"], 1)

    def test_control_archive_over_mock_sse(self):
        """Check wire adaptation for all three stages. Never interpret mock times as measurements."""
        for stage, expected in (("baseline", 0), ("diagnostics", 0), ("rubric", 1)):
            archive = ARCHIVE / stage
            attempts = {
                r["id"]: r["attempts"]
                for r in map(json.loads, (archive / "attempts.jsonl").read_bytes().splitlines())
            }

            def stream(request, attempts=attempts):
                body = json.loads(request.content)
                self.assertTrue(body["stream"])
                user = json.loads(body["messages"][-1]["content"])
                case = helpers.DATASET[user["query"]]
                attempt = attempts[case["id"]].pop(0)
                self.assertEqual(user["candidate_x"], case["answer_" + attempt["order"][0][-1]])
                if attempt["error_code"] == "NETWORK_ERROR":
                    raise httpx.ReadError("offline")
                chunks = [
                    {
                        "model": attempt["response_model"],
                        "choices": [
                            {
                                "delta": {"content": attempt["raw_verdict"]},
                                "finish_reason": attempt["finish_reason"],
                            }
                        ],
                    },
                    {"choices": [], "usage": attempt["usage"]},
                ]
                return httpx.Response(
                    200, text="".join("data: " + json.dumps(c) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
                )

            args = [
                "run",
                "--stream",
                "--judge",
                "baseline" if stage == "baseline" else "rubric",
                "--out",
                self.out / stage,
            ]
            if stage == "diagnostics":
                args.append("--diagnostics")
            elif stage == "rubric":
                args.extend(
                    ["--baseline-run", self.out / "baseline", "--diagnostics-run", self.out / "diagnostics"]
                )
            with patch.object(helpers.harness.Batch, "pause", return_value=True):
                self.assertEqual(self.cli(*args, transport=stream), expected, self.stderr.getvalue())
            self.assertFalse(any(attempts.values()))
            self.assertEqual(
                (archive / "results.jsonl").read_bytes(), (self.out / stage / "results.jsonl").read_bytes()
            )
            m, _, rows, _ = read_run(self.out / stage)
            a = aggregate(m, rows)
            self.assertEqual(distribution(a["latency"]["E2E"])["N"], len(attempts))
            self.assertEqual(a["summary"]["₽"], aggregate(m, read_run(archive)[2])["summary"]["₽"])

    def test_series_protocol(self):
        import contextlib
        import os
        import sys

        import run_luna

        def transport(request):
            reply = helpers.response(request)
            if not json.loads(request.content).get("stream"):
                return reply
            body = reply.json()
            choice = body["choices"][0]
            choice["delta"] = choice.pop("message")
            return httpx.Response(200, text="data: " + json.dumps(body) + "\n\ndata: [DONE]\n\n")

        def command(cmd, cwd):
            self.assertEqual(cmd[1:3], ["-m", "harness"])
            return self.cli(*cmd[3:], transport=transport)

        with (
            patch.dict(os.environ, {"OPENAI_API_KEY": "direct-test"}),
            patch.object(sys, "argv", ["run_luna.py", str(self.out), "--kt4-series"]),
            patch.object(run_luna.subprocess, "call", side_effect=command) as launch,
            contextlib.redirect_stdout(self.stdout),
        ):
            self.assertEqual(run_luna.main(), 4, self.stderr.getvalue())
            self.assertEqual(launch.call_count, 12)
            self.assertEqual(sum("--stream" in c.args[0] for c in launch.call_args_list), 9)
            self.assertIn("выборочное SD", self.stdout.getvalue())
            self.assertIn("rules_sha256", self.stdout.getvalue())

    def test_sse_disconnect_and_refusal_without_text(self):
        def wire(request):
            if len(self.calls) == 1:
                return httpx.Response(200, text='data: {"choices":[{"delta":{"role":"assistant"}}]}\n\n')
            return httpx.Response(
                200,
                text='data: {"choices":[{"delta":{"refusal":"private refusal"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n',
            )

        with patch.object(helpers.harness.Batch, "pause", return_value=True):
            self.cli("run", "--stream", "--limit", 1, "--out", self.out, transport=wire)
        m, _, rows, _ = read_run(self.out)
        a = aggregate(m, rows)
        self.assertEqual(a["errors"], {"NETWORK_ERROR": 1, "MODEL_REFUSAL": 1})
        self.assertEqual(a["summary"]["Без цены"], 2)
        self.assertIsNone(a["summary"]["₽"])
        self.assertEqual(a["latency"]["TTFT"], [None, None])
        self.assertNotIn("private refusal", (self.out / "spans.jsonl").read_text())
        self.assertTrue(replay_case(self.out, 1)["matches"])

    def test_compressed_phoenix_import_keeps_original_trace(self):
        import gzip

        from judging.telemetry import encode_spans, saved_spans

        self.cli("run", "--limit", 2, "--out", self.out)
        packed = self.directory / "archive"
        packed.mkdir()
        (packed / "spans.jsonl.gz").write_bytes(gzip.compress((self.out / "spans.jsonl").read_bytes()))
        events = [e for e in self.read() if e["case_id"] == 1]
        spans = list(saved_spans(packed, 1))
        self.assertEqual(len(events), len(spans))
        self.assertTrue(encode_spans(spans).SerializeToString())
        for s, e in zip(spans, events):
            self.assertEqual(s.context.trace_id, int(e["trace_id"], 16))
            self.assertEqual(s.context.span_id, int(e["span_id"], 16))
            self.assertEqual((s.start_time, s.end_time), (e["start_ns"], e["end_ns"]))
            self.assertEqual(s.parent and s.parent.span_id, e["parent_span_id"] and int(e["parent_span_id"], 16))

    def test_paired_interval_groups_repetitions_by_id(self):
        from judging.experiments import mean_accuracy_interval

        first = {1: ("tie", "tie"), 2: ("model_a", None)}
        second = {1: ("tie", None), 2: ("model_a", "model_a")}
        cycles = [
            {"rubric": (None, None, a), "baseline": (None, None, b)} for a, b in ((first, second), (second, first))
        ]
        self.assertEqual(mean_accuracy_interval(cycles), (0, 0, 0))

    def test_waiting_pairs_keep_trace_on_resume(self):
        args = ("run", "--workers", 1, "--limit", 3, "--out", self.out)
        self.assertEqual(self.cli(*args, transport=lambda request: httpx.Response(400)), 3)
        roots = {r["case_id"]: r["trace_id"] for r in self.read() if r["name"] == "judge.evaluate_pair"}
        self.assertEqual(len(roots), 3)
        self.cli(*args, "--resume")
        self.assertEqual(len(self.calls), 3)
        for span in self.read():
            self.assertEqual(span["trace_id"], roots[span["case_id"]])
