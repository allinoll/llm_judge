"""Baseline prompt, verdict parsing, and reference labels."""

from judging.common import LABELS, PROMPTS, SIDES, candidate_input, consensus_for

VERDICTS = {"X": "model_a", "Y": "model_b", "TIE": "tie"}


class BaselineJudge:
    mode = "baseline"
    max_attempts = 5
    prompt_version = "baseline-v1"

    def __init__(self, api):
        self.api = api
        self.prompt = (PROMPTS / "baseline-v1.txt").read_text(encoding="utf-8").rstrip("\n")

    def options(self):
        return self.api.options()

    def rules_for(self, case):
        return []

    def orders(self, case_id, index, dataset_hash, diagnostics):
        return {"first": SIDES}

    def payload(self, case, order, rule_ids, stage):
        return self.api.payload(self.options(), [
            {"role": "system", "content": self.prompt},
            {"role": "user", "content": candidate_input(case, order)},
        ])

    def parse(self, payload, order, rule_ids, attempt):
        error, content = self.api.extract(payload, attempt)
        if error is not None:
            return error, None
        winner = VERDICTS.get(content.strip())
        if winner is None:
            return "PARSING_ERROR", None
        return None, {"status": "ok", "winner": winner}

    def gold_for(self, case):
        _, consensus = consensus_for(case)
        verdict = case.get("expert_verdict")
        if verdict not in LABELS:
            raise ValueError(f"Кейс {case['id']}: отсутствует или некорректен expert_verdict")
        return {"consensus.winner": consensus["winner"], "expert_verdict": verdict}

    def resolve(self, logical, orders):
        return logical["first"]
