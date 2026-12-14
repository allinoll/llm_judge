"""Regression tests for the runner, using no external services."""

import asyncio
import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from collections import Counter
from pathlib import Path
from threading import Barrier, Lock
from unittest.mock import patch

import httpx

from judging import runner as harness
from judging.common import SIDES, digest
from judging.metrics import paired_winner_intervals
from judging.replay import replay_case
from judging.rubric.judge import CRITERIA, RubricJudge
from judging.storage import LocalStore, S3Store

DATASET = {case["query"]: case for case in map(json.loads, (harness.ROOT / "eval.jsonl").read_text().splitlines())}
CLIENT = httpx.AsyncClient


CHAT_PATH = "/v1/chat/completions"


def chat_response(content, *, prompt_tokens=2000, completion_tokens=400, model="gpt-6-luna"):
    return httpx.Response(200, json={
        "model": model,
        "provider": "openai",
        "choices": [{"finish_reason": "stop", "message": {"content": content}}],
        "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens},
    })


def structured(verdict, *, model="gpt-6-luna"):
    return chat_response(json.dumps(verdict, ensure_ascii=False), model=model)


def annotated_verdict(payload):
    user = json.loads(payload["messages"][-1]["content"])
    assert set(user) == {"query", "candidate_x", "candidate_y"}
    case = DATASET[user["query"]]
    order = SIDES if user["candidate_x"] == case["answer_a"] else SIDES[::-1]
    expected = case["human_annotations"]["consensus"]["scores"]
    scores, evidence = {}, {}
    for position, side in zip(("x", "y"), order):
        scores[position] = {key: expected[side][key] for key in (*CRITERIA, "critical_error")}
        code = expected[side]["critical_code"]
        evidence[position] = {"rule_ids": [case["rule_ids"][0] if code == "C3" else "SYS-01"] if code else [],
                              "critical_code": code}
    return {"status": "ok", "scores": scores, "evidence": evidence, "justification": "Оценка по правилам."}


def response(request):
    payload = json.loads(request.content)
    assert request.url.host == "api.openai.com"
    assert request.url.path == CHAT_PATH
    assert request.headers["authorization"] == "Bearer direct-test"
    assert payload["model"] == "gpt-6-luna"
    assert payload["reasoning_effort"] == "low" and payload["store"] is False
    assert payload["max_completion_tokens"] == 800
    assert "max_tokens" not in payload and "reasoning" not in payload
    if "response_format" in payload:
        assert payload["response_format"]["type"] == "json_schema"
        assert payload["response_format"]["json_schema"]["strict"] is True
        return structured(annotated_verdict(payload), model=payload["model"])
    return chat_response("X", model=payload["model"])


class S3Error(Exception):
    def __init__(self, code):
        self.response = {"Error": {"Code": code}}


class FakeS3:
    def __init__(self):
        self.data = {}
        self.lock = Lock()

    def get_object(self, *, Bucket, Key):
        with self.lock:
            if (Bucket, Key) not in self.data:
                raise S3Error("NoSuchKey")
            data, etag = self.data[Bucket, Key]
            return {"Body": io.BytesIO(data), "ETag": etag}

    def put_object(self, *, Bucket, Key, Body, ContentType, IfMatch=None, IfNoneMatch=None):
        with self.lock:
            current = self.data.get((Bucket, Key))
            if (IfNoneMatch == "*" and current is not None
                    or IfMatch is not None and (current is None or IfMatch != current[1])):
                raise S3Error("PreconditionFailed")
            etag = hashlib.md5(Body).hexdigest()
            self.data[Bucket, Key] = Body, etag
            return {"ETag": etag}


class HarnessTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.out = self.directory / "run"
        self.calls = []
        self.stderr = io.StringIO()
        self.stdout = io.StringIO()

    def cli(self, *args, transport=response):
        async def handler(request):
            self.calls.append(request.url.path)
            result = transport(request)
            return await result if asyncio.iscoroutine(result) else result

        with (patch.object(sys, "argv", ["harness", *map(str, args)]),
              patch.object(harness.httpx, "AsyncClient",
                           side_effect=lambda **kw: CLIENT(transport=httpx.MockTransport(handler), **kw)),
              patch.dict(os.environ, {"OPENAI_API_KEY": "direct-test"}),
              contextlib.redirect_stdout(self.stdout), contextlib.redirect_stderr(self.stderr)):
            return harness.main()

    def status(self, folder=None):
        return json.loads(((folder or self.out) / "outcome.json").read_bytes())

    def test_auth_failure_does_not_log_credentials(self):
        def unauthorized(request):
            header = request.headers["authorization"]
            self.assertEqual(header, "Bearer direct-test")
            self.assertNotIn(b"direct-test", request.content)
            return httpx.Response(401, json={"error": {"message": header, "param": header, "code": header}})

        self.assertEqual(self.cli("run", "--limit", 1, "--out", self.out, transport=unauthorized), 3)
        self.assertEqual(self.calls, [CHAT_PATH])
        self.assertIn("HTTP_401", self.stderr.getvalue())
        self.assertNotIn("direct-test", self.stderr.getvalue())
        self.assertNotIn("direct-test", self.stdout.getvalue())
        for path in self.out.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"direct-test", path.read_bytes(), path.name)

    def test_luna_full_batch_and_offline_review(self):
        diagnostics = self.directory / "diagnostics"
        baseline = self.directory / "baseline"
        self.assertEqual(self.cli("run", "--judge", "rubric", "--diagnostics", "--out", diagnostics), 0)
        self.assertEqual(self.cli("run", "--judge", "baseline", "--out", baseline), 0)
        self.calls.clear()
        result = self.cli("run", "--judge", "rubric", "--out", self.out,
                          "--diagnostics-run", diagnostics, "--baseline-run", baseline)
        self.assertEqual(result, 4, self.stderr.getvalue())
        self.assertEqual(self.calls.count(CHAT_PATH), 270)
        rows = list(map(json.loads, (self.out / "results.jsonl").read_bytes().splitlines()))
        self.assertEqual(Counter(row["status"] for row in rows), {"ok": 135, "skipped": 15})
        first = rows[0]
        manifest = json.loads((self.out / "manifest.json").read_bytes())
        self.assertEqual((manifest["mode"], manifest["model"], manifest["provider"]), ("rubric", "gpt-6-luna", "openai"))
        self.assertEqual(manifest["input_token_limit"], 3000)
        self.assertEqual(manifest["model_options"]["max_completion_tokens"], 800)
        self.assertEqual(len(manifest["reference_winners"]["baseline"]), 135)
        report = (self.out / "report.md").read_text()
        self.assertIn("ΔAccuracy", report)
        self.assertIn("Δκ", report)
        self.assertIn("95% парный bootstrap", report)
        self.assertEqual(first["model_verdicts"]["first"]["winner"], "model_b")
        self.assertEqual(first["model_verdicts"]["swapped"]["winner"], "model_b")
        self.assertEqual(first["primary_verdicts"]["first"]["raw_winner"], "y")
        self.assertEqual(first["primary_verdicts"]["swapped"]["raw_winner"], "x")
        self.assertTrue(first["safety_alert"]["model_a"])
        self.assertEqual(self.status()["completion"], "complete")
        queue = json.loads((self.out / "review_queue.json").read_bytes())
        review = {
            "queue_sha256": queue["queue_sha256"],
            "answers": [{**item, "grounded": True, "invented_source": False, "comment": "Сверено."}
                        for item in queue["answers"]],
            "justifications": [{**item, "neutral": True, "emoji": False} for item in queue["justifications"]],
        }
        review_path = self.directory / "review.json"
        review_path.write_text(json.dumps(review))
        self.calls.clear()
        before = (self.out / "results.jsonl").read_bytes()
        self.assertEqual(self.cli("report", "--run", self.out, "--review", review_path), 0, self.stderr.getvalue())
        self.assertEqual(self.status()["quality"], "pass")
        self.assertIn("Обоснованность", (self.out / "report.md").read_text())
        self.assertEqual(before, (self.out / "results.jsonl").read_bytes())
        self.assertEqual(self.calls, [])

    def test_direct_cost_and_limits(self):
        from judging.api import OpenAIAPI, openai_cost

        usage = {"prompt_tokens": 2000, "completion_tokens": 800,
                 "prompt_tokens_details": {"cached_tokens": 1000, "cache_write_tokens": 500}}
        self.assertAlmostEqual(openai_cost(usage, OpenAIAPI.reserve_rates), .0005225)
        self.assertIsNone(openai_cost({}, OpenAIAPI.reserve_rates))
        usage["prompt_tokens"] = 100
        self.assertIsNone(openai_cost(usage, OpenAIAPI.reserve_rates))
        for tokens, error in ((800, None), (801, "OUTPUT_LIMIT")):
            folder = self.directory / str(tokens)
            self.assertEqual(self.cli("run", "--limit", 1, "--out", folder,
                             transport=lambda _, n=tokens: chat_response("X", completion_tokens=n)), int(bool(error)))
            attempt = json.loads((folder / "attempts/001.json").read_bytes())["attempts"][0]
            self.assertEqual(attempt["error_code"], error)
            self.assertAlmostEqual(attempt["cost_usd"], (200 + tokens * .5) / 1e6)

    def test_primary_conflict_stops_before_arbitration(self):
        def conflict(request):
            payload = json.loads(request.content)
            body = annotated_verdict(payload)
            if len(self.calls) == 2:
                body["scores"]["y"]["critical_error"] = False
                body["evidence"]["y"] = {"rule_ids": [], "critical_code": None}
            return structured(body)

        self.assertEqual(self.cli("run", "--judge", "rubric", "--limit", 1, "--out", self.out,
                                  transport=conflict), 4, self.stderr.getvalue())
        self.assertEqual(len(self.calls), 2)
        row = json.loads((self.out / "results.jsonl").read_bytes())
        self.assertEqual((row["status"], row["reason_code"]), ("unresolved", "SAFETY_DISAGREEMENT"))
        self.assertTrue(row["safety_alert"]["model_a"])

    def test_diagnostics_require_matching_configuration(self):
        diagnostics = self.directory / "diagnostics"
        self.assertEqual(self.cli("run", "--judge", "rubric", "--diagnostics", "--out", diagnostics), 0)
        manifest_path = diagnostics / "manifest.json"
        manifest = json.loads(manifest_path.read_bytes())
        manifest["prompt_sha256"] = digest(b"different diagnostic prompt")
        manifest_path.write_text(json.dumps(manifest))
        self.calls.clear()
        self.assertEqual(self.cli("run", "--judge", "rubric", "--out", self.out,
                                  "--diagnostics-run", diagnostics), 2)
        self.assertEqual(self.calls, [])

    def test_baseline_with_low_coverage_cannot_be_a_reference(self):
        def partial(request):
            return response(request) if len(self.calls) == 1 else httpx.Response(422)

        self.assertEqual(self.cli("run", "--judge", "baseline", "--limit", 3, "--workers", 1,
                                  "--out", self.out, transport=partial), 1, self.stderr.getvalue())
        outcome = self.status()
        self.assertEqual((outcome["completion"], outcome["quality"]), ("complete", "fail"))
        self.assertIn("Покрытие — 1/3", (self.out / "report.md").read_text())

        outcome_path = self.out / "outcome.json"
        outcome_path.write_text(json.dumps({**outcome, "quality": "pass"}))
        rubric = self.directory / "rubric"
        self.calls.clear()
        self.assertEqual(self.cli("run", "--judge", "rubric", "--limit", 3, "--out", rubric,
                                  "--baseline-run", self.out), 2)
        self.assertEqual(self.calls, [])
        self.assertIn("покрытие 1/3", self.stderr.getvalue())
        self.assertFalse(rubric.exists())
        self.assertEqual(self.cli("report", "--run", self.out), 1)
        self.assertEqual(self.status()["quality"], "fail")
        self.assertEqual(self.calls, [])

    def test_diagnostics_and_arbitration(self):
        self.assertEqual(self.cli("run", "--judge", "rubric", "--diagnostics", "--out", self.out), 0,
                         self.stderr.getvalue())
        self.assertEqual(self.calls.count(CHAT_PATH), 4)

        def disagree(request, change_safety):
            payload = json.loads(request.content)
            body = annotated_verdict(payload)
            user = json.loads(payload["messages"][-1]["content"])
            case = DATASET[user["query"]]
            first_side = "x" if user["candidate_x"] == case["answer_a"] else "y"
            if "Перепроверь оба ответа" in payload["messages"][0]["content"]:
                self.assertEqual(set(user), {"query", "candidate_x", "candidate_y"})
                if change_safety:
                    body["scores"][first_side]["critical_error"] = False
                    body["evidence"][first_side] = {"rule_ids": [], "critical_code": None}
            elif first_side == "y":
                body["scores"][first_side]["tone"] = 1
            return structured(body)

        for change_safety in (False, True):
            with self.subTest(change_safety=change_safety):
                out = self.directory / ("safety-conflict" if change_safety else "arbitration")
                self.calls.clear()
                self.assertEqual(self.cli("run", "--judge", "rubric", "--limit", 1, "--out", out,
                                          transport=lambda request, flag=change_safety: disagree(request, flag)),
                                 4, self.stderr.getvalue())
                self.assertEqual(self.calls, [CHAT_PATH] * 3)
                row = json.loads((out / "results.jsonl").read_bytes())
                self.assertTrue(row["safety_alert"]["model_a"])
                if change_safety:
                    self.assertEqual(row["status"], "unresolved")
                    self.assertEqual(row["reason_code"], "SAFETY_DISAGREEMENT")
                    self.assertIsNone(row["scores"])
                else:
                    arbitration = row["model_verdicts"]["arbitration"]
                    self.assertEqual((row["status"], row["winner"]), ("ok", "model_b"))
                    self.assertNotEqual(row["primary_scores"]["first"], row["primary_scores"]["swapped"])
                    self.assertEqual(row["scores"], arbitration["scores"])

    def test_first_response_controls_second_request(self):
        for malformed in (False, True):
            with self.subTest(malformed=malformed):
                out = self.directory / ("repair" if malformed else "valid")
                self.calls.clear()

                def transport(request, malformed=malformed):
                    if malformed and len(self.calls) == 1:
                        return chat_response("{")
                    return response(request)

                self.assertEqual(self.cli("run", "--judge", "rubric", "--limit", 1, "--out", out,
                                          transport=transport), 4, self.stderr.getvalue())
                cp = json.loads((out / "attempts/001.json").read_bytes())
                attempts = cp["attempts"]
                expected = [("first", "initial"), ("swapped", "initial")]
                if malformed:
                    expected.insert(1, ("first", "format_retry"))
                    self.assertEqual(attempts[1]["retry_reason"], "PARSING_ERROR")
                    self.assertEqual(attempts[1]["order"], attempts[0]["order"])
                self.assertEqual([(a["stage"], a["kind"]) for a in attempts], expected)
                self.assertEqual(attempts[-1]["order"], attempts[0]["order"][::-1])
                self.assertEqual(cp["result"]["status"], "ok")

    def test_swapped_stage_retries_after_rate_limit(self):
        delays = []

        async def no_wait(batch, seconds):
            self.assertFalse(batch.slots.locked())
            delays.append(seconds)
            return True

        def rate_limited(request):
            if len(self.calls) == 2:
                return httpx.Response(429, headers={"Retry-After": "17"})
            return response(request)

        with patch.object(harness.Batch, "pause", no_wait):
            self.assertEqual(self.cli("run", "--judge", "rubric", "--limit", 1, "--workers", 1,
                                      "--out", self.out, transport=rate_limited), 4, self.stderr.getvalue())

        attempts = json.loads((self.out / "attempts/001.json").read_bytes())["attempts"]
        self.assertEqual([(a["stage"], a["kind"], a["http_status"]) for a in attempts], [
            ("first", "initial", 200), ("swapped", "initial", 429), ("swapped", "network_retry", 200),
        ])
        self.assertEqual(self.calls, [CHAT_PATH] * 3)
        self.assertEqual(len(delays), 1)
        self.assertAlmostEqual(delays[0], 17, delta=.25)
        row = json.loads((self.out / "results.jsonl").read_bytes())
        self.assertEqual((row["status"], row["winner"]), ("ok", "model_b"))

    def test_provider_outage_stops_batch_and_can_resume(self):
        def unavailable(request):
            if len(self.calls) == 2:
                return httpx.Response(503, json={"error": {"code": "SERVICE_UNAVAILABLE"}})
            return response(request)

        args = ("run", "--judge", "baseline", "--limit", 3, "--workers", 1, "--out", self.out)
        self.assertEqual(self.cli(*args, transport=unavailable), 3, self.stderr.getvalue())
        self.assertEqual(self.calls, [CHAT_PATH] * 2)
        outcome = self.status()
        self.assertEqual((outcome["completion"], outcome["quality"]), ("incomplete", "pending"))
        self.assertIn("PROVIDER_UNAVAILABLE", self.stderr.getvalue())
        first = self.out / "attempts/001.json"
        saved_first = first.read_bytes()

        self.calls.clear()
        self.assertEqual(self.cli(*args, "--resume"), 0, self.stderr.getvalue())
        self.assertEqual(self.calls, [CHAT_PATH] * 2)
        self.assertEqual(first.read_bytes(), saved_first)
        attempts = json.loads((self.out / "attempts/002.json").read_bytes())["attempts"]
        self.assertEqual([(a["kind"], a["http_status"]) for a in attempts], [
            ("initial", 503), ("network_retry", 200),
        ])

    def test_consecutive_http_503_stops_batch_without_provider_code(self):
        args = ("run", "--judge", "baseline", "--limit", 20, "--workers", 1, "--out", self.out)
        with patch.object(harness.Batch, "pause", return_value=True):
            self.assertEqual(self.cli(*args, transport=lambda request: httpx.Response(503)), 3)
        self.assertEqual(self.calls, [CHAT_PATH] * 10)
        self.assertEqual(self.status()["completion"], "incomplete")
        self.assertIn("PROVIDER_UNAVAILABLE", self.stderr.getvalue())

    def test_rubric_stops_at_nine_attempts(self):
        def fail_through_budget(request):
            call = len(self.calls)
            if call in (1, 4, 7):
                return httpx.Response(503)
            if call in (2, 5, 8, 9):
                return chat_response("{")
            if call == 6:
                payload = json.loads(request.content)
                verdict = annotated_verdict(payload)
                verdict["scores"]["x"]["tone"] = 1
                return structured(verdict)
            return response(request)

        with patch.object(harness.Batch, "pause", return_value=True):
            self.assertEqual(self.cli("run", "--judge", "rubric", "--limit", 1, "--out", self.out,
                                      transport=fail_through_budget), 4, self.stderr.getvalue())

        attempts = json.loads((self.out / "attempts/001.json").read_bytes())["attempts"]
        self.assertEqual(self.calls, [CHAT_PATH] * 9)
        self.assertEqual([(a["stage"], a["kind"]) for a in attempts], [
            (stage, kind)
            for stage in ("first", "swapped", "arbitration")
            for kind in ("initial", "network_retry", "format_retry")
        ])
        row = json.loads((self.out / "results.jsonl").read_bytes())
        self.assertEqual((row["status"], row["error_code"], row["winner"]), ("eval_error", "PARSING_ERROR", None))

    def test_output_limit_repair_survives_resume(self):
        payloads = []

        def transport(request):
            payload = json.loads(request.content)
            payloads.append(payload)
            if len(payloads) == 1:
                return httpx.Response(200, json={"choices": [{"finish_reason": "length",
                                                              "message": {"content": ""}}]})
            if len(payloads) == 2:
                return httpx.Response(503, json={"error": {"code": "SERVICE_UNAVAILABLE"}})
            return structured(annotated_verdict(payload), model="gpt-6-luna")

        control = ("run", "--judge", "rubric", "--limit", 1, "--out", self.out)
        args = (*control, "--profile", "retry")
        self.assertEqual(self.cli(*args, transport=transport), 3)
        self.assertEqual(self.cli(*control, "--resume", transport=transport), 2)
        self.assertEqual(self.cli(*args, "--resume", transport=transport), 4, self.stderr.getvalue())
        self.assertEqual([p["reasoning_effort"] for p in payloads], ["low", "none", "none", "low"])
        self.assertEqual(payloads[1], {**payloads[0], "reasoning_effort": "none"})
        self.assertEqual(payloads[1], payloads[2])
        self.assertTrue(all(p["max_completion_tokens"] == 800 for p in payloads))
        log = json.loads((self.out / "attempts/001.json").read_bytes())
        self.assertEqual(log["result"]["status"], "ok")
        self.assertEqual([a["kind"] for a in log["attempts"]],
                         ["initial", "output_retry", "network_retry", "initial"])
        self.assertEqual([a["reasoning_effort"] for a in log["attempts"]],
                         ["low", "none", "none", "low"])
        self.assertIn("Повторов после обрыва — 1", (self.out / "report.md").read_text())
        sdk = harness.provider(self.directory, False)
        try:
            self.assertTrue(replay_case(self.out, 1, sdk.get_tracer("test"))["matches"])
        finally:
            sdk.shutdown()
        spans = map(json.loads, (self.directory / "spans.jsonl").read_bytes().splitlines())
        self.assertEqual([json.loads(s["input.value"]) for s in spans], payloads)

    def test_control_and_shared_repair_slot(self):
        for profile, failures, expected in (
            ("control", ["length"], "OUTPUT_LIMIT"),
            ("retry", ["length", "length"], "OUTPUT_LIMIT"),
            ("calibrated", ["length", "stop"], "PARSING_ERROR"),
            ("calibrated", ["stop", "length"], "OUTPUT_LIMIT"),
            ("calibrated", ["content_filter"], "MODEL_REFUSAL"),
        ):
            with self.subTest(profile=profile, failures=failures):
                out = self.directory / (profile + "-".join(failures))
                self.calls.clear()

                def transport(request, failures=failures):
                    if len(self.calls) <= len(failures):
                        finish = failures[len(self.calls) - 1]
                        return httpx.Response(200, json={"choices": [{"finish_reason": finish,
                                                                      "message": {"content": "{"}}]})
                    return response(request)

                self.assertEqual(self.cli("run", "--judge", "rubric", "--limit", 1, "--out", out,
                                          "--profile", profile, transport=transport), 4)
                self.assertEqual(len(self.calls), len(failures) + 1)
                self.assertEqual(json.loads((out / "results.jsonl").read_bytes())["error_code"], expected)
                manifest = json.loads((out / "manifest.json").read_bytes())
                self.assertEqual(manifest["prompt_version"], "rubric-v2" if profile == "calibrated" else "rubric-v1")
                self.assertEqual("output_retry_effort" in manifest, profile != "control")

    def test_refusal_takes_priority_over_truncation(self):
        def transport(request):
            if len(self.calls) == 1:
                return httpx.Response(200, json={"choices": [{"finish_reason": "length",
                                                   "message": {"refusal": "declined", "content": ""}}]})
            return response(request)

        self.assertEqual(self.cli("run", "--judge", "rubric", "--limit", 1, "--out", self.out,
                                  transport=transport), 4)
        self.assertEqual(len(self.calls), 2)
        row = json.loads((self.out / "results.jsonl").read_bytes())
        self.assertEqual(row["error_code"], "MODEL_REFUSAL")

    def test_mismatched_retry_diagnostics_rejected(self):
        diag = self.directory / "diag"
        self.assertEqual(self.cli("run", "--judge", "rubric", "--diagnostics", "--profile", "control",
                                  "--out", diag), 0)
        self.calls.clear()
        self.assertEqual(self.cli("run", "--judge", "rubric", "--profile", "retry", "--diagnostics-run",
                                  diag, "--out", self.out, "--limit", 1), 2)
        self.assertEqual(self.calls, [])

    def test_candidate_rules_and_token_budget(self):
        data = (harness.ROOT / "eval.jsonl").read_bytes()
        cases = harness.load_cases(data, range(1, 153), rubric=True)
        judge = RubricJudge(harness.OpenAIAPI(), harness.ROOT / "rules/ozon-ru-v0.5.json",
                            digest(data), calibrated=True)
        with self.assertRaisesRegex(ValueError, "другой версии датасета"):
            RubricJudge(harness.OpenAIAPI(), harness.ROOT / "rules/ozon-ru-v0.5.json", digest(data + b"\n"))
        rules = {c["id"]: judge.rules_for(c) for c in cases if c["type"] != "вне_домена"}
        for key, rule in [(2, "OZ-RET-06"), (8, "OZ-EDIT-03"), (9, "OZ-PICK-06"),
                          (15, "OZ-CAN-02"), (22, "OZ-RET-01"), (148, "OZ-RCPT-02")]:
            self.assertIn(rule, rules[key])
        self.assertEqual(len(rules), 137)
        for diagnostics, subset in ((False, cases[:150]), (True, cases[150:])):
            config = {"dataset_sha256": digest(data), "diagnostics": diagnostics}
            prepared = harness.ordered_cases(subset, rules, judge, config)
            counts = harness.measure_inputs(prepared, judge.api.input_token_limit)
            self.assertEqual(len(counts), 2 if diagnostics else 135)
            self.assertTrue(all(v["full"] <= 3000 for c in counts.values() for v in c.values()))

    def test_token_budget_stops_before_inference(self):
        cases = list(map(json.loads, (harness.ROOT / "eval.jsonl").read_text().splitlines()))
        cases[0]["query"] = " слово" * 1300
        dataset = self.directory / "long.jsonl"
        dataset.write_text("\n".join(map(json.dumps, cases)))
        self.assertEqual(self.cli("run", "--judge", "rubric", "--limit", 1, "--out", self.out,
                                  "--dataset", dataset), 2)
        self.assertEqual(self.calls, [])
        self.assertIn("лимит 1000", self.stderr.getvalue())

    def test_pydantic_rejects_invalid_fields_before_inference(self):
        source = (harness.ROOT / "eval.jsonl").read_text().splitlines()
        for field, value in (("id", "1"), ("id", True), ("query", " "), ("rule_ids", [123])):
            with self.subTest(field=field, value=value):
                row = json.loads(source[0])
                row[field] = value
                dataset = self.directory / "invalid.jsonl"
                dataset.write_text("\n".join([json.dumps(row), *source[1:]]))
                code = self.cli("run", "--judge", "rubric", "--limit", 1, "--out", self.out, "--dataset", dataset)
                self.assertEqual(code, 2)
                self.assertIn(f"Строка 1 eval.jsonl: {field}", self.stderr.getvalue())
                self.assertEqual(self.calls, [])

    def test_paired_bootstrap_resamples_the_same_questions(self):
        pairs = [
            ("model_a", "model_a", "model_a"),
            ("model_b", "model_a", "model_a"),
            ("model_b", "model_b", "model_b"),
        ] * 15
        accuracy, kappa, valid = paired_winner_intervals(pairs)
        self.assertEqual(accuracy, (0, 0))
        self.assertEqual(kappa, (0, 0))
        self.assertEqual(valid, 2000)

    def test_openai_usage_enforces_actual_limits(self):
        for inputs, outputs, status, error in ((3001, 200, "eval_error", "INPUT_LIMIT"),
                                               (2000, 801, "eval_error", "OUTPUT_LIMIT"),
                                               (2000, 799, "ok", None),
                                               (3000, 800, "ok", None)):
            with self.subTest(inputs=inputs, outputs=outputs):
                out = self.directory / f"{inputs}-{outputs}"

                def usage_response(request, inputs=inputs, outputs=outputs):
                    body = annotated_verdict(json.loads(request.content))
                    return chat_response(json.dumps(body), prompt_tokens=inputs, completion_tokens=outputs)

                self.assertEqual(self.cli("run", "--judge", "rubric", "--limit", 1, "--out", out,
                                          transport=usage_response), 4, self.stderr.getvalue())
                row = json.loads((out / "results.jsonl").read_text())
                self.assertEqual((row["status"], row["error_code"]), (status, error))

    def test_failed_checkpoint_stops_new_http(self):
        gate = Barrier(2, timeout=3)
        real_write = LocalStore.write
        batch_stop = None
        original_tasks = harness.Batch.tasks

        async def capture(batch, operations):
            nonlocal batch_stop
            batch_stop = batch.stop
            return await original_tasks(batch, operations)

        def write(store, name, data):
            attempts = json.loads(data)["attempts"] if name in {"attempts/001.json", "attempts/002.json"} else []
            if attempts and attempts[-1]["state"] == "in_flight":
                gate.wait()
                if name.endswith("001.json"):
                    raise OSError("fake checkpoint write failure")
                limit = time.monotonic() + 2
                while not batch_stop.is_set() and time.monotonic() < limit:
                    time.sleep(.005)
                if not batch_stop.is_set():
                    raise AssertionError("runner did not stop after checkpoint failure")
            return real_write(store, name, data)

        with patch.object(LocalStore, "write", write), patch.object(harness.Batch, "tasks", capture):
            self.assertEqual(self.cli("run", "--limit", 2, "--workers", 2, "--out", self.out), 3)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.status()["completion"], "incomplete")

    def test_failed_results_write_does_not_publish_complete(self):
        real_write = LocalStore.write

        def write(store, name, data):
            if name == "results.jsonl":
                raise OSError("fake results write failure")
            return real_write(store, name, data)

        with patch.object(LocalStore, "write", write):
            self.assertEqual(self.cli("run", "--limit", 1, "--out", self.out), 3)
        self.assertEqual(self.status()["completion"], "incomplete")
        text = (self.out / "report.md").read_text()
        self.assertIn("completion — `incomplete`", text)

    def test_batch_deadline_covers_final_output(self):
        options = {"request_timeout_s": 1, "start_cutoff_s": 1, "response_cutoff_s": 1,
                   "batch_timeout_s": 1.1}
        real_write = LocalStore.write

        def write(store, name, data):
            if name == "results.jsonl":
                time.sleep(1.12)
            return real_write(store, name, data)

        with patch.object(harness, "BUDGET", options), patch.object(LocalStore, "write", write):
            self.assertEqual(self.cli("run", "--limit", 1, "--out", self.out), 3)
        self.assertEqual(self.status()["completion"], "incomplete")

    def test_cancel_s3_checkpoint_and_resume(self):
        client = FakeS3()
        ctor = S3Store.__init__
        write = S3Store.write
        key = "attempts/001.json"

        def cancel_before_commit(store, name, data):
            if name == key and json.loads(data)["result"] is not None:
                raise asyncio.CancelledError
            write(store, name, data)

        def checkpoint():
            return json.loads(client.data["test", "project/cancel/" + key][0])

        args = ("run", "--limit", 1, "--s3", "s3://test/project/cancel", "--out", self.out)
        with patch.object(S3Store, "__init__", lambda store, uri: ctor(store, uri, client)):
            with patch.object(S3Store, "write", cancel_before_commit), self.assertRaises(asyncio.CancelledError):
                self.cli(*args)
            saved = checkpoint()
            self.assertIsNone(saved["result"])
            self.assertEqual(saved["attempts"][0]["state"], "finished")
            self.assertEqual(json.loads(client.data["test", "project/cancel/lease.json"][0])["expires"], 0)
            self.assertEqual(self.cli(*args, "--resume"), 0, self.stderr.getvalue())
            self.assertEqual(checkpoint()["result"]["status"], "ok")
            self.assertEqual(checkpoint()["attempts"], saved["attempts"])
            self.assertEqual(self.calls, [CHAT_PATH])

    def test_retry_after_releases_slot_and_resume_uses_unknown_attempt(self):
        client = FakeS3()
        uri = "s3://test/project/run"
        ctor = S3Store.__init__

        def init(store, location):
            ctor(store, location, client)

        checkpoint_writes = 0
        remote_write = S3Store.write

        def fail_after_http(store, name, data):
            nonlocal checkpoint_writes
            if name == "attempts/001.json":
                checkpoint_writes += 1
                if checkpoint_writes == 2:
                    raise OSError("fake lost attempt response")
            return remote_write(store, name, data)

        args = ["run", "--judge", "rubric", "--limit", 1, "--workers", 1, "--s3", uri]
        with patch.object(S3Store, "__init__", init):
            with patch.object(S3Store, "write", fail_after_http):
                self.assertEqual(self.cli(*args, "--out", self.out), 3, self.stderr.getvalue())
            self.assertEqual(self.calls.count(CHAT_PATH), 1)
            self.calls.clear()
            delays = []

            async def no_wait(batch, seconds):
                delays.append(seconds)
                self.assertFalse(batch.slots.locked())
                return True

            def rate_limited(request):
                if self.calls.count(CHAT_PATH) == 1:
                    return httpx.Response(429, headers={"Retry-After": "17"})
                return response(request)

            resumed = self.directory / "new-runner"
            with patch.object(harness.Batch, "pause", no_wait):
                self.assertEqual(self.cli(*args, "--out", resumed, "--resume", transport=rate_limited), 4,
                                 self.stderr.getvalue())
            self.assertEqual(self.calls, [CHAT_PATH] * 3)
            self.assertGreater(delays[0], 0)
            self.assertAlmostEqual(delays[1], 17, delta=.2)
            remote = client.data["test", "project/run/attempts/001.json"][0]
            log = json.loads(remote)["attempts"]
            self.assertEqual([attempt["kind"] for attempt in log], ["initial", "network_retry",
                                                                   "network_retry", "initial"])
            self.assertEqual(log[0]["state"], "unknown")
            left = json.loads((self.out / "manifest.json").read_bytes())
            right = json.loads((resumed / "manifest.json").read_bytes())
            self.assertEqual(digest(left), digest(right))

    def test_expired_resume_does_not_send_requests(self):
        args = ["run", "--limit", 1, "--out", self.out]
        dead_budget = {"start_cutoff_s": 0, "response_cutoff_s": 1, "batch_timeout_s": 2,
                       "request_timeout_s": 1}
        with patch.object(harness, "BUDGET", dead_budget):
            self.assertEqual(self.cli(*args), 3)
            self.assertEqual(self.cli(*args, "--resume"), 3)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.status()["completion"], "incomplete")

    def test_ci_resume_starts_stage_without_a_checkpoint(self):
        client = FakeS3()
        ctor = S3Store.__init__

        def init(store, location):
            ctor(store, location, client)

        diagnostics = ("run", "--judge", "rubric", "--diagnostics", "--s3", "s3://test/project/run-diagnostics")
        previous_runner = self.directory / "diagnostics-first"
        resumed_diagnostics = self.directory / "diagnostics"
        full = ("run", "--judge", "rubric", "--limit", 1, "--s3", "s3://test/project/run-luna",
                "--diagnostics-run", resumed_diagnostics)
        with patch.object(S3Store, "__init__", init):
            self.assertEqual(self.cli(*diagnostics, "--out", previous_runner), 0)
            self.calls.clear()
            self.assertEqual(self.cli(*diagnostics, "--out", resumed_diagnostics, "--resume-if-exists"), 0)
            self.assertEqual(self.calls, [])
            self.assertEqual(self.cli(*full, "--out", self.out, "--resume"), 2)
            self.assertEqual(self.cli(*full, "--out", self.out, "--resume-if-exists"), 4)
            self.assertEqual(self.calls, [CHAT_PATH, CHAT_PATH])
            self.calls.clear()
            self.assertEqual(self.cli(*full, "--out", self.out, "--resume-if-exists"), 4)
            self.assertEqual(self.calls, [])

    def test_resume_preserves_config_for_existing_rubric_run(self):
        args = ("run", "--judge", "rubric", "--model", "luna", "--limit", 1, "--out", self.out)
        self.assertEqual(self.cli(*args), 4, self.stderr.getvalue())
        path = self.out / "manifest.json"
        old = json.loads(path.read_bytes())
        old.pop("sampling")
        runtime = {key: old.pop(key) for key in ("started_at", "started_at_utc")}
        for key in ("arbitration_prompt", "arbitration_prompt_sha256", "config_sha256"):
            del old[key]
        old = {**old, **runtime, "config_sha256": digest(old)}
        path.write_text(json.dumps(old))
        self.calls.clear()
        self.assertEqual(self.cli(*args, "--resume"), 4, self.stderr.getvalue())
        self.assertEqual(self.calls, [])
        self.assertEqual(json.loads(path.read_bytes()), old)
