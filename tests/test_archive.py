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
