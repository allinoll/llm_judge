"""Shared dataset paths, labels, and serialized inputs."""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROMPTS = ROOT / "prompts"
SIDES = ("model_a", "model_b")
LABELS = (*SIDES, "tie")


# The arbitration text used by manifests written before it was versioned separately.
LEGACY_ARBITRATION_SHA256 = "57b3c29c1fe3707522804a8ed80e9b0936312ffc6d3a221bad265f15a310a8ab"


def digest(value):
    if not isinstance(value, bytes):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()
    return hashlib.sha256(value).hexdigest()


def config_digest(manifest):
    """Version 1 hashes the configuration before attaching runtime and reference data."""
    if manifest.get("version") != 1:
        raise ValueError("Неизвестная версия манифеста")
    excluded = {"config_sha256", "reference_winners", "sampling", "started_at", "started_at_utc"}
    return digest({key: value for key, value in manifest.items() if key not in excluded})


def verify_manifest(manifest, sampling):
    for field, value in (
        ("prompt_sha256", digest(manifest["system_prompt"].encode())),
        ("gold_sha256", digest(manifest["gold"])),
        ("config_sha256", config_digest(manifest)),
    ):
        if manifest.get(field) != value:
            raise ValueError(f"Неверный хеш {field}")
    if manifest.get("sampling") != sampling:
        raise ValueError("Изменились параметры генерации")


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
