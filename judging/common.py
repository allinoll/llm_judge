"""Shared dataset paths, labels, and serialized inputs."""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROMPTS = ROOT / "prompts"
SIDES = ("model_a", "model_b")
LABELS = (*SIDES, "tie")


def digest(value):
    if not isinstance(value, bytes):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()
    return hashlib.sha256(value).hexdigest()


def candidate_input(case, order):
    texts = dict(zip(SIDES, (case["answer_a"], case["answer_b"])))
    return json.dumps(
        {"query": case["query"], "candidate_x": texts[order[0]], "candidate_y": texts[order[1]]},
        ensure_ascii=False,
    )


def consensus_for(case):
    annotations = case.get("human_annotations")
    consensus = annotations.get("consensus") if isinstance(annotations, dict) else None
    if not isinstance(consensus, dict) or consensus.get("winner") not in LABELS:
        raise ValueError(f"Кейс {case['id']}: отсутствует или некорректен consensus.winner")
    return annotations, consensus
