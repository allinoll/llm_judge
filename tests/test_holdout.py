"""Offline checks for a prospective split. All mock labels stay in a temporary directory."""

import contextlib
import csv
import json
import os
import shutil
import sys
import unittest
from unittest.mock import patch

import httpx

import run_luna
from judging import holdout
from judging.observations import read_run
from judging.replay import replay_case
from judging.runner import measure_inputs, ordered_cases
from tests import test_harness as helpers


class HoldoutTest(unittest.TestCase):
    cli = helpers.HarnessTest.cli

    def setUp(self):
        helpers.HarnessTest.setUp(self)
        self.folder = self.directory / "holdout"
        self.folder.mkdir()
        for name in ("holdout.jsonl", "expert_1.csv", "expert_2.csv"):
            shutil.copyfile(holdout.FOLDER / name, self.folder / name)
        self.enterContext(patch.object(holdout, "FOLDER", self.folder))
        self.enterContext(contextlib.redirect_stdout(self.stdout))

    def test_inputs(self):
        cases, judge = holdout.inputs(self.folder)
        queries = {" ".join(c["query"].casefold().split()) for c in cases}
        self.assertEqual(len(queries), 30)
        self.assertTrue(queries.isdisjoint(" ".join(q.casefold().split()) for q in helpers.DATASET))
        self.assertTrue(set(holdout.IDS).isdisjoint(c["id"] for c in helpers.DATASET.values()))
        rules = {c["id"]: judge.rules_for(c) for c in cases if c["type"] != "вне_домена"}
        self.assertEqual(len(rules), 27)
        prepared = ordered_cases(cases, rules, judge, {"dataset_sha256": holdout.SOURCE_SHA, "diagnostics": False})
        self.assertEqual(len(measure_inputs(prepared, 3000)), 27)
        with self.assertRaises(ValueError):
            holdout.reconcile(self.folder, True)
        self.assertEqual(self.cli("run", "--holdout", "--out", self.out), 2)
        self.assertFalse(self.calls)

    def fill(self, name):
        path = self.folder / (name + ".csv")
        with path.open(encoding="utf-8-sig", newline="") as file:
            header, *rows = csv.reader(file, delimiter=";")
        for row in rows:
            row[-5:] = ["2", "2", "2", "-", "Тест"]
        if name == "expert_2":
            rows[1][-5:] = ["1", "0", "2", "C2", "SYS-01 тест"]
        with path.open("w", encoding="utf-8-sig", newline="") as file:
            csv.writer(file, delimiter=";").writerows([header, *rows])
        return rows

    def test_team_consensus(self):
        shutil.copyfile(self.folder / "expert_1.csv", self.folder / "team.csv")
        self.fill("team")
        cases, judge = holdout.inputs(self.folder)
        scores = holdout.team_scores(self.folder, cases, judge)
        holdout.save_frozen(self.folder, cases, judge, {}, scores)
        frozen = holdout.frozen_source(self.folder)
        domain = [json.loads(line) for line in frozen.splitlines()][:27]
        for case in domain:
            self.assertEqual(set(case["human_annotations"]), {"consensus", "protocol"})
            self.assertIsNone(judge.gold_for(case)["expert_1"])
        path = self.folder / "team.csv"
        path.write_bytes(path.read_bytes().replace(b";2;2;2;-;", b";1;2;2;-;", 1))
        with self.assertRaisesRegex(ValueError, "team.csv"):
            holdout.frozen_source(self.folder)

    def test_series(self):
        first = self.fill("expert_1")
        second = self.fill("expert_2")
        self.assertEqual(first[0][3], second[1][3])
        holdout.reconcile(self.folder)
        with self.assertRaises(ValueError):
            holdout.reconcile(self.folder, True)
        agreed = self.fill("consensus")
        self.assertEqual([r[:2] for r in agreed], [["153", "model_a"]])
        holdout.reconcile(self.folder, True)
        holdout.frozen_source(self.folder)

        def transport(request):
            payload = json.loads(request.content)
            self.assertTrue(payload["stream"])
            self.assertEqual(
                set(json.loads(payload["messages"][-1]["content"])), {"query", "candidate_x", "candidate_y"}
            )
            reply = helpers.chat_response("X")
            if "response_format" in payload:
                reply = helpers.structured(
                    {
                        "status": "ok",
                        "justification": "Проверка.",
                        "scores": {
                            s: {"factuality": 2, "policy": 2, "tone": 2, "critical_error": False} for s in "xy"
                        },
                        "evidence": {s: {"rule_ids": [], "critical_code": None} for s in "xy"},
                    }
                )
            body = reply.json()
            choice = body["choices"][0]
            choice["delta"] = choice.pop("message")
            return httpx.Response(200, text="data: " + json.dumps(body) + "\n\ndata: [DONE]\n\n")

        def command(cmd, cwd):
            return self.cli(*cmd[3:], transport=transport)

        with (
            patch.dict(os.environ, {"OPENAI_API_KEY": "direct-test"}),
            patch.object(sys, "argv", ["run_luna.py", str(self.out), "--holdout-series"]),
            patch.object(run_luna.subprocess, "call", side_effect=command) as launch,
        ):
            self.assertIn(run_luna.main(), (1, 4), self.stderr.getvalue())
            self.assertEqual(launch.call_count, 6, self.stderr.getvalue())
        self.assertEqual(len(self.calls), 243)
        for mode in ("baseline", "rubric"):
            folder = self.out / "control-1" / mode
            manifest, _, rows, _ = read_run(folder)
            self.assertEqual(manifest["split"], "holdout")
            self.assertEqual(sum(r["status"] == "skipped" for r in rows), 3)
            self.assertTrue(replay_case(folder, 153)["matches"])
        (self.folder / "frozen.sha256").write_text("modified")
        with self.assertRaises(ValueError):
            holdout.frozen_source(self.folder)
