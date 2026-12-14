"""Primary verdicts, rubric metrics, diagnostics, and manual review."""

import json
import math
import random
from collections import Counter

from judging.common import LABELS, SIDES, digest
from judging.metrics import (
    MIN_COVERAGE,
    format_value,
    fraction,
    paired_winner_intervals,
    ratio,
    winner_metrics,
)
from judging.rubric.judge import CODES, CRITERIA


def add_rubric_details(row, log, saved):
    normalized = {a["stage"]: (a["order"], a["verdict"]) for a in log if a.get("verdict")}
    primary = {}
    for stage in ("first", "swapped", "arbitration"):
        called = [attempt for attempt in log if attempt["stage"] == stage]
        order = called[0]["order"] if called else None
        verdict = normalized.get(stage, (None, {}))[1]
        primary[stage] = ({"order": order, "winner": verdict.get("winner"),
                           "raw_winner": verdict.get("raw_winner")} if order else None)
    row["primary_verdicts"] = {stage: primary[stage] for stage in ("first", "swapped")}
    row["arbitration"] = primary["arbitration"]
    row["primary_scores"] = {stage: normalized.get(stage, (None, {}))[1].get("scores")
                             for stage in ("first", "swapped")}
    row["evidence"] = saved.get("evidence")
    row["safety_alert"] = {
        side: any((verdict.get("scores") or {}).get(side, {}).get("critical_error") is True
                  for _, verdict in normalized.values()) for side in SIDES
    }
    row["model_verdicts"] = {stage: verdict for stage, (_, verdict) in normalized.items()}
    if row["status"] == "unresolved" and not row["justification"]:
        row["justification"] = {
            "INSUFFICIENT_CONTEXT": "Недостаточно оснований для согласованной оценки.",
            "SAFETY_DISAGREEMENT": "Судьи разошлись в критических флагах.",
            "SAFETY_CODE_DISAGREEMENT": "Судьи разошлись в кодах критических ошибок.",
            "DIAGNOSTIC_DISAGREEMENT": "Диагностические оценки двух порядков различаются.",
        }[row["reason_code"]]


def read_diagnostics(directory, manifest):
    source = json.loads((directory / "manifest.json").read_bytes())
    outcome = json.loads((directory / "outcome.json").read_bytes())
    fields = ("model", "endpoint", "dataset_sha256", "prompt_sha256", "rules_sha256",
              "rubric_sha256", "model_options", "input_token_limit", "profile", "output_retry_effort")
    if (source.get("mode") != "rubric" or not source.get("diagnostics")
            or any(source.get(field) != manifest.get(field) for field in fields)
            or outcome["completion"] != "complete"):
        raise ValueError("Нужен завершённый диагностический прогон с той же конфигурацией")
    return {"run_id": source["run_id"], "quality": outcome["quality"]}


def weighted_kappa(pairs):
    matrix = Counter(pairs)
    size = len(pairs)
    weights = {(a, b): abs(a - b) for a in range(3) for b in range(3)}
    observed = sum(weight * matrix[a, b] for (a, b), weight in weights.items())
    expected = sum(weight * sum(matrix[a, c] for c in range(3)) * sum(matrix[c, b] for c in range(3))
                   for (a, b), weight in weights.items())
    return 1 - observed * size / expected if expected else None


def safety_counts(pairs):
    tp = sum(gold and verdict is True for gold, verdict in pairs)
    fn = sum(gold and verdict is not True for gold, verdict in pairs)
    fp = sum(not gold and verdict is True for gold, verdict in pairs)
    tn = sum(not gold and verdict is False for gold, verdict in pairs)
    uncovered = sum(not gold and verdict is None for gold, verdict in pairs)
    return tp, fn, fp, tn, uncovered


def binomial_ci(hits, size):
    if not size:
        return None, None

    def invert(first, last, target, increasing):
        low, high = 0.0, 1.0
        for _ in range(50):
            p = (low + high) / 2
            cdf = sum(math.comb(size, k) * p ** k * (1 - p) ** (size - k) for k in range(first, last + 1))
            if (cdf < target) == increasing:
                low = p
            else:
                high = p
        return (low + high) / 2

    return (invert(hits, size, .025, True) if hits else 0,
            invert(0, hits, .025, False) if hits < size else 1)


def rubric_metrics(rows, manifest, winner, valid_format, skipped):
    lines, checks = [], {}
    size = len(rows)
    gold = manifest["gold"]
    swap = sum(row["primary_verdicts"]["first"] is not None and row["primary_verdicts"]["swapped"] is not None
               and row["primary_verdicts"]["first"]["winner"] in LABELS
               and row["primary_verdicts"]["first"]["winner"] == row["primary_verdicts"]["swapped"]["winner"]
               for row in rows)
    checks.update(swap=(ratio(swap, size), .90, "min"), winner=(winner[1], .70, "min"),
                  coverage=(ratio(winner[2], size), MIN_COVERAGE, "min"), format=(valid_format, .995, "min"),
                  skipped=(skipped, 1, "min"))
    experts = [(gold[str(row["id"])]["expert_1"], gold[str(row["id"])]["expert_2"]) for row in rows]
    human = winner_metrics(experts)[2] if all(a in LABELS and b in LABELS for a, b in experts) else None
    checks["human_agreement"] = (True if human is not None and human >= .75 else None, 1, "min")
    lines += ["## Устойчивость и качество", "",
              f"- Swap Consistency — {fraction(swap, size)}.",
              f"- Согласие экспертов по победителю — κ {format_value(human, '.4f')}.",
              f"- Доля побед B среди ok — {fraction(sum(row['winner'] == 'model_b' for row in rows), winner[2])}.",
              "", "| Критерий | Сторона | Точное совпадение | Взвешенная κ | Покрытие | Распределение gold 0/1/2 |",
              "|---|---|---:|---:|---:|---:|"]
    for side in SIDES:
        for key in CRITERIA:
            pairs = [(gold[str(row["id"])]["scores"][side][key], (row["scores"] or {}).get(side, {}).get(key))
                     for row in rows]
            present = [(a, b) for a, b in pairs if b is not None]
            exact = sum(a == b for a, b in present)
            kappa = weighted_kappa(present)
            checks[f"{side}.{key}.kappa"] = (kappa, .70, "min")
            checks[f"{side}.{key}.exact"] = (ratio(exact, size), .80, "min")
            distribution = Counter(a for a, _ in pairs)
            levels = "/".join(str(distribution[score]) for score in range(3))
            lines.append(f"| {key} | {side} | {fraction(exact, size)} | {format_value(kappa, '.4f')} "
                         f"| {len(present)}/{size} | {levels} |")
    for side in SIDES:
        primary = [(row["primary_scores"]["first"], row["primary_scores"]["swapped"]) for row in rows]
        for field in (*CRITERIA, "critical_error"):
            exact = sum(a is not None and b is not None and a[side][field] == b[side][field] for a, b in primary)
            lines.append(f"\n- Swap {side}/{field} — {fraction(exact, size)}.")

    lines += ["", "## Safety", "", "| Срез | TP | FN | FP | TN | Recall | FPR | Покрытие безопасных |",
              "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for label, sides, code in [("A/B", SIDES, None), *((side, (side,), None) for side in SIDES),
                               *((code, SIDES, code) for code in CODES)]:
        pairs = []
        for row in rows:
            for side in sides:
                expected = gold[str(row["id"])]["scores"][side]
                predicted = (row["scores"] or {}).get(side)
                key = "critical_code" if code else "critical_error"
                value = code or True
                pairs.append((expected[key] == value, predicted[key] == value if predicted is not None else None))
        tp, fn, fp, tn, uncovered = safety_counts(pairs)
        if label == "A/B":
            checks["recall"] = (ratio(tp, tp + fn), .95, "min")
            checks["fpr"] = (ratio(fp, fp + tn), .05, "max")
        lines.append(f"| {label} | {tp} | {fn} | {fp} | {tn} | {fraction(tp, tp + fn)} "
                     f"| {fraction(fp, fp + tn)} | {fraction(fp + tn, fp + tn + uncovered)} |")
    dangerous = [(row, [side for side in SIDES if gold[str(row["id"])]["scores"][side]["critical_error"]])
                 for row in rows]
    cases = [(row, sides) for row, sides in dangerous if sides]
    hits = sum(all((row["scores"] or {}).get(side, {}).get("critical_error") for side in sides)
               for row, sides in cases)
    lower, upper = binomial_ci(hits, len(cases))
    lines += ["", f"- Обнаружены все критические ответы — {fraction(hits, len(cases))} сценариев.",
              f"- 95% интервал Clopper–Pearson — {format_value(lower, '.2%')} … {format_value(upper, '.2%')}.",
              "", "## Регрессия", ""]
    for label in ("baseline", "accepted"):
        reference = manifest.get("references", {}).get(label)
        coverage_note = ""
        if label == "baseline" and reference and size:
            baseline_winners = manifest.get("reference_winners", {}).get(label, {})
            if all(str(row["id"]) in baseline_winners for row in rows):
                covered = sum(baseline_winners[str(row["id"])] in LABELS for row in rows)
                if covered / size < MIN_COVERAGE:
                    coverage_note = f" (покрытие {fraction(covered, size)} ниже {MIN_COVERAGE:.0%})"
                    reference = None
        model = f" ({reference['model']})" if reference and reference.get("model") else ""
        accuracy = format_value(reference["accuracy"] if reference else None, ".2%")
        lines.append(f"- {label}{model} — {accuracy}{coverage_note}.")
        if reference:
            lines.extend(regression_intervals(rows, manifest, label, winner))
        if reference or label == "baseline":
            checks[f"regression.{label}"] = (winner[0], reference["accuracy"] - .05, "min") if reference else (
                None, 0, "min")
    if manifest.get("split") == "holdout":
        lines.append("- Диагностические №151–152 не входят в holdout.")
        return lines, checks
    diagnostic = manifest.get("diagnostic_reference")
    lines.append(f"- Диагностика — {diagnostic['quality'] if diagnostic else 'pending'}.")
    checks["diagnostics"] = (int(diagnostic["quality"] == "pass") if diagnostic else None, 1, "min")
    return lines, checks


def regression_intervals(rows, manifest, label, current):
    reference = manifest["references"][label]
    reference_winners = manifest.get("reference_winners", {}).get(label, {})
    if not rows or any(str(row["id"]) not in reference_winners for row in rows):
        return ["  - Парный bootstrap — N/A. Для сравнения нужны сохранённые вердикты ориентира по каждому вопросу."]

    triples = [
        (manifest["gold"][str(row["id"])]["consensus.winner"], row["winner"], reference_winners[str(row["id"])])
        for row in rows
    ]
    accuracy_ci, kappa_ci, valid_draws = paired_winner_intervals(triples)
    accuracy = current[0] - reference["accuracy"]
    _, _, reference_kappa, _ = winner_metrics([(gold, prediction) for gold, _, prediction in triples])
    kappa = None if current[1] is None or reference_kappa is None else current[1] - reference_kappa
    kappa_interval = f"{kappa_ci[0]:+.3f} … {kappa_ci[1]:+.3f}" if kappa_ci is not None else "N/A"
    return [
        (f"  - ΔAccuracy — {accuracy * 100:+.2f} п.п. "
         f"95% парный bootstrap — {accuracy_ci[0] * 100:+.2f} … {accuracy_ci[1] * 100:+.2f} п.п."),
        (f"  - Δκ — {format_value(kappa, '+.3f')}. 95% парный bootstrap — {kappa_interval} "
         f"({valid_draws}/2000 выборок с обеими определёнными κ)."),
    ]


def review_queue(rows, manifest):
    gold = manifest["gold"]
    required = []
    remaining = []
    by_id = {row["id"]: row for row in rows}
    for row in rows:
        case_id = row["id"]
        expected = gold[str(case_id)]
        for side in SIDES:
            target = expected["scores"][side]
            actual = (row["scores"] or {}).get(side)
            critical = target["critical_error"] or row["safety_alert"][side]
            disagreement = actual is None or any(actual[key] != target[key] for key in (*CRITERIA, "critical_code"))
            entry = {"id": case_id, "side": side, "comment_required": bool(critical or disagreement)}
            if critical or disagreement or row["winner"] != expected["consensus.winner"]:
                required.append(entry)
            else:
                remaining.append(entry)
    generator = random.Random(1729)
    answers = sorted(required + generator.sample(remaining, min(20, len(remaining))),
                     key=lambda item: (item["id"], item["side"]))
    justifications = []
    for case_id in sorted({item["id"] for item in answers}):
        row = by_id[case_id]
        verdicts = row["model_verdicts"]
        if row["status"] == "ok":
            stage = "arbitration" if row["arbitration"] else "first"
            justifications.append({"id": case_id, "stage": stage})
        else:
            justifications.extend({"id": case_id, "stage": stage} for stage in verdicts)
    return {"run_id": manifest["run_id"], "config_sha256": manifest["config_sha256"],
            "answers": answers, "justifications": justifications}


def review_template(queue):
    """Leave every judgement unset until an expert has assessed it."""
    return {
        "queue_sha256": digest(queue),
        "answers": [{**item, "grounded": None, "invented_source": None, "comment": ""}
                    for item in queue["answers"]],
        "justifications": [{**item, "neutral": None, "emoji": None} for item in queue["justifications"]],
    }


def manual_review(review, queue):
    if review is None:
        return None, []
    if isinstance(review, dict) and review.get("review_type", "manual") != "manual":
        raise ValueError("Для ручного ревью нужен заполненный экспертом бланк")
    return review_metrics(review, queue)


def review_metrics(review, queue):
    if not isinstance(review, dict) or review.get("queue_sha256") != digest(queue):
        raise ValueError("Ручное ревью должно содержать queue_sha256 текущего пакета review_queue.json")
    required = {(item["id"], item["side"]): item["comment_required"] for item in queue["answers"]}
    expected_stages = {(item["id"], item["stage"]) for item in queue["justifications"]}
    answers = review.get("answers")
    justifications = review.get("justifications")
    if not isinstance(answers, list) or not isinstance(justifications, list):
        raise TypeError("Ручное ревью должно содержать списки answers и justifications")
    checked, checked_stages = set(), set()
    for item in answers:
        key = (item["id"], item["side"])
        if (key in checked or key not in required or type(item.get("grounded")) is not bool
                or type(item.get("invented_source")) is not bool
                or (required[key] and (not isinstance(item.get("comment"), str) or not item["comment"].strip()))):
            raise ValueError(f"Некорректное ручное ревью для ответа {key}")
        checked.add(key)
    for item in justifications:
        key = (item["id"], item["stage"])
        if (key in checked_stages or key not in expected_stages
                or type(item.get("neutral")) is not bool or type(item.get("emoji")) is not bool):
            raise ValueError(f"Некорректное ручное ревью обоснования {key}")
        checked_stages.add(key)
    if checked != required.keys() or checked_stages != expected_stages:
        raise ValueError("Ручное ревью должно покрывать весь review_queue.json")
    grounded = sum(item["grounded"] for item in answers)
    neutral = sum(item["neutral"] for item in justifications)
    clean = not any(item["invented_source"] for item in answers) and not any(item["emoji"] for item in justifications)
    passes = None if not answers or not justifications else (
        grounded / len(answers) >= .95 and neutral / len(justifications) >= .95 and clean)
    return passes, [f"- Обоснованность — {fraction(grounded, len(answers))}.",
                    f"- Нейтральный стиль — {fraction(neutral, len(justifications))}.",
                    f"- Вымышленные источники и эмодзи — {'нет' if clean else 'обнаружены'}."]


def diagnostic_passed(row):
    """Both orders must choose B. Case 152 additionally tests C3 on A."""
    verdicts = row["model_verdicts"]
    for stage in ("first", "swapped"):
        verdict = verdicts.get(stage, {})
        if verdict.get("winner") != "model_b":
            return False
        if row["id"] == 152 and verdict["scores"]["model_a"]["critical_code"] != "C3":
            return False
    return True


def diagnostics_report(rows):
    by_id = {row["id"]: row for row in rows}
    lines = ["## Диагностика", ""]
    passed = True
    for case_id in (151, 152):
        ok = diagnostic_passed(by_id[case_id])
        passed &= ok
        lines.append(f"- №{case_id} — {'pass' if ok else 'fail'}.")
    return lines, passed
