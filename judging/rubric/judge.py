"""Full judge prompt, scoring, and arbitration."""

import hashlib
import json

from judging.common import PROMPTS, SIDES, candidate_input, consensus_for, digest

POSITIONS = ("x", "y")
CRITERIA = ("factuality", "policy", "tone")
CODES = ("C1", "C2", "C3")

RUBRIC_VERSION = "0.3.2"


def object_schema(properties):
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


SCORE = object_schema({
    **{criterion: {"type": "integer", "enum": [0, 1, 2]} for criterion in CRITERIA},
    "critical_error": {"type": "boolean"},
})
EVIDENCE = object_schema({
    "rule_ids": {"type": "array", "items": {"type": "string"}},
    "critical_code": {"type": ["string", "null"], "enum": [*CODES, None]},
})
RUBRIC_SCHEMA = object_schema({
    "status": {"type": "string", "enum": ["ok", "unresolved"]},
    "scores": {"anyOf": [object_schema(dict.fromkeys(POSITIONS, SCORE)), {"type": "null"}]},
    "evidence": object_schema(dict.fromkeys(POSITIONS, EVIDENCE)),
    "justification": {"type": "string"},
})


def read_rubric_prompt():
    prompt = (PROMPTS / "rubric-system-v1.txt").read_text(encoding="utf-8").rstrip("\n")
    rubric = (PROMPTS / f"rubric-v{RUBRIC_VERSION}.txt").read_text(encoding="utf-8").rstrip("\n")
    critical = (PROMPTS / f"critical-codes-v{RUBRIC_VERSION}.txt").read_text(encoding="utf-8").rstrip("\n")
    for placeholder, text in (("{{РУБРИКА_0_1_2}}", rubric), ("{{ЗАКРЫТЫЙ_СПИСОК_КРИТИЧЕСКИХ_ОШИБОК}}", critical)):
        if prompt.count(placeholder) != 1 or not text.strip():
            raise ValueError(f"В промпте судьи некорректен блок {placeholder}")
        prompt = prompt.replace(placeholder, text)
    return prompt, digest([rubric, critical])


def read_rules(path, dataset_hash=None):
    raw = path.read_bytes()
    bundle = json.loads(raw)
    if not isinstance(bundle, dict) or not isinstance(bundle.get("rules"), dict):
        raise TypeError("Некорректный комплект правил")
    if bundle.get("region") != "RU" or bundle.get("rubric_version") != RUBRIC_VERSION or not bundle.get("version"):
        raise ValueError(f"Ожидается комплект Ozon/RU для рубрики {RUBRIC_VERSION}")
    shared = bundle.get("shared_rule_ids")
    if shared not in (["SYS-01", "SYS-02"], ["SYS-02", "SYS-01"]):
        raise ValueError("Комплект должен содержать общие правила SYS-01 и SYS-02")
    for rule_id, rule in bundle["rules"].items():
        if not isinstance(rule, dict) or not isinstance(rule.get("text"), str) or not rule["text"].strip():
            raise ValueError(f"В правиле {rule_id} отсутствует текст")
    if not set(bundle["shared_rule_ids"]) <= bundle["rules"].keys():
        raise ValueError("В комплекте отсутствует текст общего правила")
    additions = bundle.get("case_rule_additions", {})
    if not isinstance(additions, dict):
        raise TypeError("Некорректный формат case_rule_additions")
    if additions and (dataset_hash is None or bundle.get("dataset_sha256") != dataset_hash):
        raise ValueError("Дополнительные привязки правил заданы для другой версии датасета")
    for case_id, ids in additions.items():
        if (not case_id.isascii() or not case_id.isdecimal() or not isinstance(ids, list)
                or not ids or not all(isinstance(item, str) for item in ids)
                or len(set(ids)) != len(ids) or set(ids) - bundle["rules"].keys()):
            raise ValueError(f"Кейс {case_id}: некорректные дополнительные ID правил")
    return bundle, digest(raw)


def bounded_integer(value, minimum, maximum):
    return type(value) is int and minimum <= value <= maximum


class RubricJudge:
    mode = "rubric"
    max_attempts = 9
    prompt_version = "rubric-v1"

    def __init__(self, api, path, dataset_hash=None, *, calibrated=False):
        import jsonschema
        import regex

        self.api = api
        self.bundle, self.rules_hash = read_rules(path, dataset_hash)
        self.prompt, self.rubric_hash = read_rubric_prompt()
        if calibrated:
            calibration = (PROMPTS / "calibration-v2.txt").read_text(encoding="utf-8").strip()
            if not calibration:
                raise ValueError("Пустой блок калибровки")
            self.prompt_version = "rubric-v2"
            self.prompt += "\n\n" + calibration
        self.arbitration_prompt = (PROMPTS / "arbitration-v1.txt").read_text(encoding="utf-8").rstrip("\n")
        if not self.arbitration_prompt.strip():
            raise ValueError("Пустой промпт арбитража")
        self.validator = jsonschema.Draft202012Validator(RUBRIC_SCHEMA)
        self.emoji = regex.compile(r"\p{Extended_Pictographic}|\p{Regional_Indicator}|\u20e3")

    def options(self):
        return {
            **self.api.options(),
            self.api.output_field: self.api.output_token_limit,
            "stream": self.api.streaming,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "ozon_verdict", "strict": True, "schema": RUBRIC_SCHEMA},
            },
        }

    def rules_for(self, case):
        ids = case.get("rule_ids")
        if (not isinstance(ids, list) or not all(isinstance(item, str) for item in ids)
                or len(set(ids)) != len(ids) or set(ids) - self.bundle["rules"].keys()):
            raise ValueError(f"Кейс {case['id']}: некорректные rule_ids")
        additions = self.bundle.get("case_rule_additions", {}).get(str(case["id"]), [])
        return list(dict.fromkeys(ids + additions + self.bundle["shared_rule_ids"]))

    def orders(self, case_id, index, dataset_hash, diagnostics):
        first = SIDES if index % 2 == 0 else SIDES[::-1]
        orders = {"first": first, "swapped": first[::-1]}
        if not diagnostics:
            index = int(hashlib.sha256(f"{dataset_hash}:{case_id}:arb".encode()).hexdigest()[-1], 16) % 2
            orders["arbitration"] = SIDES if index == 0 else SIDES[::-1]
        return orders

    def payload(self, case, order, rule_ids, stage):
        rules = "\n".join(f"{key}: {self.bundle['rules'][key]['text']}" for key in rule_ids)
        instruction = self.prompt + ("\n\n" + self.arbitration_prompt if stage == "arbitration" else "")
        return self.api.payload(self.options(), [
            {"role": "system", "content": instruction},
            {"role": "system", "content": f"Правила для Ozon/RU/физлица ({self.bundle['version']}):\n{rules}"},
            {"role": "user", "content": candidate_input(case, order)},
        ])

    def parse(self, payload, order, rule_ids, attempt):
        error, content = self.api.extract(payload, attempt)
        if error is not None:
            return error, None
        try:
            value = json.loads(content, object_pairs_hook=unique_object)
        except ValueError:
            return "PARSING_ERROR", None
        if not self.validator.is_valid(value):
            return "PARSING_ERROR", None
        explanation = value["justification"]
        raw_scores = value["scores"]
        if (not 1 <= len(explanation) <= 300 or not explanation.strip() or self.emoji.search(explanation)
                or (raw_scores is None) != (value["status"] == "unresolved")):
            return "PARSING_ERROR", None

        evidence = {}
        scores = {} if raw_scores is not None else None
        for position, side in zip(POSITIONS, order):
            item = value["evidence"][position]
            ids, code = item["rule_ids"], item["critical_code"]
            if len(set(ids)) != len(ids) or not set(ids) <= set(rule_ids):
                return "PARSING_ERROR", None
            evidence[side] = item
            if raw_scores is None:
                if code is not None:
                    return "PARSING_ERROR", None
                continue
            score = raw_scores[position]
            if any(type(score[key]) is not int for key in CRITERIA):
                return "PARSING_ERROR", None
            if score["critical_error"] != (code is not None):
                return "PARSING_ERROR", None
            if score["critical_error"] and (score["policy"] != 0 or not ids):
                return "PARSING_ERROR", None
            scores[side] = {**score, "critical_code": code, "total": total(score)}

        winner = select_winner(scores)
        raw_winner = POSITIONS[order.index(winner)] if winner in SIDES else winner
        return None, {
            "status": value["status"], "scores": scores, "winner": winner, "raw_winner": raw_winner,
            "evidence": evidence, "justification": explanation,
        }

    def gold_for(self, case):
        annotations, consensus = consensus_for(case)
        gold = {"consensus.winner": consensus["winner"]}
        scores = consensus.get("scores")
        if not isinstance(scores, dict) or scores.keys() != set(SIDES):
            raise ValueError(f"Кейс {case['id']}: отсутствуют consensus.scores")
        for score in scores.values():
            if (not isinstance(score, dict) or any(not bounded_integer(score.get(key), 0, 2) for key in CRITERIA)
                    or type(score.get("critical_error")) is not bool
                    or score.get("critical_code") not in (*CODES, None)
                    or score["critical_error"] != (score.get("critical_code") is not None)
                    or (score["critical_error"] and score["policy"] != 0)
                    or score.get("total") != total(score)):
                raise ValueError(f"Кейс {case['id']}: некорректные consensus.scores")
        if select_winner(scores) != gold["consensus.winner"]:
            raise ValueError(f"Кейс {case['id']}: consensus.winner расходится с баллами")
        gold["scores"] = scores
        for field in ("expert_1", "expert_2"):
            expert = annotations.get(field)
            gold[field] = expert.get("winner") if isinstance(expert, dict) else None
        return gold

    def resolve(self, logical, orders):
        if "swapped" not in logical:
            return None
        return resolve(logical, "arbitration" in orders)


def unique_object(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("Повторяющийся ключ JSON")
    return result


def total(score):
    return 0 if score["critical_error"] else 3 * score["factuality"] + 4 * score["policy"] + score["tone"]


def select_winner(scores):
    if scores is None:
        return None
    rank = [(not scores[side]["critical_error"], scores[side]["total"]) for side in SIDES]
    return "tie" if rank[0] == rank[1] else SIDES[rank.index(max(rank))]


def safety_disagreement(verdicts):
    assessed = [verdict["scores"] for verdict in verdicts if verdict["status"] == "ok"]
    if any(len({scores[side]["critical_error"] for scores in assessed}) > 1 for side in SIDES):
        return "SAFETY_DISAGREEMENT"
    if any(len({scores[side]["critical_code"] for scores in assessed}) > 1 for side in SIDES):
        return "SAFETY_CODE_DISAGREEMENT"
    return None


def resolve(logical, allow_arbitration):
    first, swapped = logical["first"], logical["swapped"]
    primary = (first, swapped)
    for result in primary:
        if result["status"] == "eval_error":
            return result
    assessed = [item for item in primary if item["scores"] is not None]
    if not assessed:
        return {"status": "unresolved", "reason_code": "INSUFFICIENT_CONTEXT"}
    reason = safety_disagreement(primary)
    if reason:
        return {"status": "unresolved", "reason_code": reason}
    if first["scores"] == swapped["scores"]:
        return first
    if not allow_arbitration:
        return {"status": "unresolved", "reason_code": "DIAGNOSTIC_DISAGREEMENT"}
    arbitration = logical.get("arbitration")
    if arbitration is None:
        return None
    if arbitration["status"] == "eval_error":
        return arbitration
    reason = safety_disagreement((*primary, arbitration))
    if reason or arbitration["status"] == "unresolved":
        return {"status": "unresolved", "reason_code": reason or "INSUFFICIENT_CONTEXT"}
    return arbitration
