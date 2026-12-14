"""Recount the saved automated assessment without changing manual acceptance."""
import json
from collections import Counter

from judging.common import ROOT, digest
from judging.rubric.report import review_metrics


def recount():
    folder = ROOT / "runs/kt4/control-1/rubric"
    review = json.loads((ROOT / "review-control-1.automated.json").read_bytes())
    queue = json.loads((folder / "review_queue.json").read_bytes())
    checksum = queue.pop("queue_sha256")
    raw = (folder / "attempts.jsonl").read_bytes()
    if (review.get("review_type") != "automated" or review["run_id"] != queue["run_id"]
            or checksum != digest(queue) or review["attempts_sha256"] != digest(raw)):
        raise ValueError("Проверка не соответствует архиву control-1")
    passed, lines = review_metrics(review, queue)
    records = {row["id"]: row for row in map(json.loads, raw.splitlines())}
    statuses = Counter()
    grounded = Counter()
    for item in review["answers"]:
        record = records[item["id"]]
        status = record["result"]["status"]
        if item["status"] != status or item["trace_id"] != record["trace_id"]:
            raise ValueError(f"Неверная привязка ответа №{item['id']}")
        statuses[status] += 1
        grounded[status] += item["grounded"]
    for item in review["justifications"]:
        record = records[item["id"]]
        attempt = next(a for a in reversed(record["attempts"])
                       if a["stage"] == item["stage"] and a.get("verdict"))
        verdict = attempt["verdict"]
        if (item["trace_id"] != record["trace_id"] or item["order"] != attempt["order"]
                or item["text"] != verdict["justification"] or item["evidence"] != verdict.get("evidence")):
            raise ValueError(f"Расхождение с объяснением №{item['id']} на этапе {item['stage']}")
    lines.extend(f"- {k} — {grounded[k]}/{n}." for k, n in statuses.items())
    return passed, lines


if __name__ == "__main__":
    passed, lines = recount()
    print("Автоматизированная проверка control-1", *lines, "Пороги выполнены" if passed else "Пороги не выполнены",
          sep="\n")
