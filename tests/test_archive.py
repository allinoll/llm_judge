"""Replay the submitted Luna responses without a key, tokenizer or HTTP."""
import contextlib
import io
import json
import shutil
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

from judging.api import OpenAIAPI, openai_cost
from judging.baseline.judge import BaselineJudge
from judging.common import ROOT, digest
from judging.dataset import load_cases
from judging.rubric.judge import RubricJudge
from judging.runner import report


class ArchiveTest(unittest.TestCase):
    def test_openai_luna_800(self):
        for folder, version, calibrated in (("kt3-openai-luna-800", "0.3", False),
                                            ("luna-calibrated-05", "0.5", True),
                                            ("luna-retry-03", "0.3", False)):
            with self.subTest(folder=folder):
                self.replay(ROOT / "runs" / folder, version, calibrated)

    def replay(self, source, version, calibrated):
        data = (ROOT / "eval.jsonl").read_bytes()
        api = OpenAIAPI()
        rubric = RubricJudge(api, ROOT / f"rules/ozon-ru-v{version}.json", digest(data), calibrated=calibrated)
        baseline = {}
        with tempfile.TemporaryDirectory() as directory:
            for stage in ("baseline", "diagnostics", "rubric"):
                archive = source / stage
                out = Path(directory) / stage
                out.mkdir()
                for name in ("manifest.json", "outcome.json", "attempts.jsonl"):
                    shutil.copyfile(archive / name, out / name)
                checkpoints = {r["id"]: r for r in map(json.loads, (out / "attempts.jsonl").read_bytes().splitlines())}
                manifest = json.loads((out / "manifest.json").read_bytes())
                judge = BaselineJudge(api) if stage == "baseline" else rubric
                self.assertEqual(manifest["dataset_sha256"], digest(data))
                self.assertEqual(manifest["model_options"], judge.options())
                self.assertEqual(manifest["model_options"]["max_completion_tokens"], 800)
                self.assertEqual(manifest["model"], api.model)
                self.assertEqual(manifest["endpoint"], api.endpoint)
                self.assertEqual(manifest["system_prompt"], judge.prompt)
                cases = load_cases(data, manifest["case_ids"], rubric=stage != "baseline")
                domain = [c for c in cases if c["type"] != "вне_домена"]
                self.assertEqual(len(domain), 2 if stage == "diagnostics" else 135)
                self.assertEqual(manifest["gold"], {str(c["id"]): judge.gold_for(c) for c in domain})
                if stage != "baseline":
                    self.assertEqual(manifest["rules_sha256"], rubric.rules_hash)
                    self.assertEqual(manifest["rubric_sha256"], rubric.rubric_hash)
                    self.assertEqual(manifest["arbitration_prompt"], rubric.arbitration_prompt)
                if stage == "rubric":
                    self.assertEqual(manifest["reference_winners"]["baseline"], baseline)
                winners = {}
                for index, case in enumerate(domain):
                    key = case["id"]
                    checkpoint = checkpoints[key]
                    orders = judge.orders(key, index, digest(data), stage == "diagnostics")
                    logical = {}
                    for attempt in checkpoint["attempts"]:
                        step = attempt["stage"]
                        self.assertEqual(attempt["order"], list(orders[step]))
                        self.assertEqual(attempt["rule_ids"], judge.rules_for(case))
                        if attempt.get("http_status") == 200:
                            price = openai_cost(attempt["usage"], manifest["pricing_usd_per_million"])
                            self.assertAlmostEqual(price, attempt["cost_usd"], places=12)
                            choice = {"finish_reason": attempt["finish_reason"],
                                      "message": {"content": attempt.get("raw_verdict")}}
                            error, verdict = judge.parse({"choices": [choice]}, orders[step], attempt["rule_ids"], {})
                            self.assertEqual((error, verdict), (attempt["error_code"], attempt["verdict"]))
                        else:
                            error, verdict = attempt["error_code"], None
                        logical[step] = verdict or {"status": "eval_error", "error_code": error}
                    result = judge.resolve(logical, orders)
                    self.assertEqual(result, checkpoint["result"], key)
                    winners[str(key)] = result.get("winner")
                if stage == "baseline":
                    baseline = winners
                with contextlib.redirect_stdout(io.StringIO()):
                    code = report(Namespace(run=out, s3=None, review=None))
                self.assertEqual(code, 1 if stage == "rubric" else 0)
                for name in ("results.jsonl", "report.md", "outcome.json"):
                    self.assertEqual((out / name).read_bytes(), (archive / name).read_bytes(), name)
                if stage != "diagnostics":
                    summary = (out / "report.md").read_text().split("## Эталон `consensus.winner`")[1]
                    print(f"\n{source.name}, {stage}", *summary.strip().splitlines()[:3], sep="\n")

    def test_kt4_telemetry(self):
        from judging.observations import read_run
        from judging.telemetry import SENSITIVE, journal_lines

        seen = set()
        for cycle in ("control-1", "control-2", "control-3", "bridge"):
            for stage in ("baseline", "diagnostics", "rubric"):
                folder = ROOT / "runs/kt4" / cycle / stage
                with self.subTest(cycle=cycle, stage=stage):
                    m, outcome, rows, broken = read_run(folder)
                    self.assertEqual(outcome["completion"], "complete")
                    self.assertEqual(m["dataset_sha256"], digest((ROOT / "eval.jsonl").read_bytes()))
                    self.assertEqual(broken, 0)
                    self.assertEqual(bool(m["model_options"].get("stream")), cycle != "bridge")
                    self.assertEqual(m["workers"], 10)
                    self.assertEqual(
                        len([r for r in rows if r["status"] != "skipped"]), 2 if stage == "diagnostics" else 135
                    )
                    for row in rows:
                        if row["status"] == "skipped":
                            self.assertFalse(row["calls"])
                            continue
                        self.assertGreater(row["e2e"], 0)
                        self.assertNotIn(row["trace_id"], seen)
                        seen.add(row["trace_id"])
                        spans = {s["span_id"]: s for s in row["spans"] if s["name"] != "export.error"}
                        self.assertEqual(sum(s["name"] == "judge.evaluate_pair" for s in spans.values()), 1)
                        for s in spans.values():
                            if s["parent_span_id"]:
                                self.assertIn(s["parent_span_id"], spans)
                        for a in row["calls"]:
                            req = spans[a["request_span_id"]]
                            self.assertEqual(req["number"], a["number"])
                            self.assertEqual(req["case_id"], row["id"])
                            self.assertEqual(req.get("cost_usd"), a.get("cost_usd"))
                            self.assertNotIn("human_annotations", req["input.value"])
                            if "ttft_s" in a:
                                self.assertNotEqual(cycle, "bridge")
                                self.assertLessEqual(a["ttft_s"], a["http_latency_s"])
                    self.assertFalse(any(SENSITIVE.search(line.decode()) for line in journal_lines(folder)))
                    with tempfile.TemporaryDirectory() as d:
                        out = Path(d)
                        for name in ("manifest.json", "outcome.json", "attempts.jsonl"):
                            shutil.copyfile(folder / name, out / name)
                        with contextlib.redirect_stdout(io.StringIO()):
                            report(Namespace(run=out, s3=None, review=None))
                        for name in ("report.md", "results.jsonl", "outcome.json"):
                            self.assertEqual((out / name).read_bytes(), (folder / name).read_bytes())

    def test_review_queues_and_recorded_evidence(self):
        from judging.observations import read_run
        from judging.rubric.report import manual_review, review_queue, review_template

        judge = RubricJudge(OpenAIAPI(), ROOT / "rules/ozon-ru-v0.3.json")
        for path in sorted((ROOT / "runs/kt4").glob("*/rubric")):
            manifest, _, rows, _ = read_run(path)
            domain = {r["id"]: r for r in rows if r["status"] != "skipped"}
            queue = review_queue(list(domain.values()), manifest)
            draft = review_template(queue)
            saved = json.loads((path / "review_queue.json").read_bytes())
            self.assertEqual(saved, {**queue, "queue_sha256": draft["queue_sha256"]})
            with self.assertRaises(ValueError):
                manual_review(draft, queue)
            for item in queue["justifications"]:
                row = domain[item["id"]]
                verdict = row["model_verdicts"][item["stage"]]
                self.assertFalse(judge.emoji.search(verdict["justification"]))
                request = next(s for s in row["spans"] if s["name"] == "openai.request"
                               and s["stage"] == item["stage"] and s.get("verdict"))
                rules = json.loads(request["input.value"])["messages"][1]["content"]
                for evidence in verdict["evidence"].values():
                    for key in evidence["rule_ids"]:
                        self.assertIn(f"{key}: {manifest['rule_context'][key]}", rules)
