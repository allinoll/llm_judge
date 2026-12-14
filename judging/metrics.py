"""Shared agreement, coverage, and display calculations."""

import math
import random
from collections import Counter

from judging.common import LABELS

GOLD_FIELDS = ("expert_verdict", "consensus.winner")
MIN_COVERAGE = .95


def percentile(sorted_values, quantile):
    if not sorted_values:
        return None
    position = (len(sorted_values) - 1) * quantile
    lower = math.floor(position)
    upper = math.ceil(position)
    return sorted_values[lower] + (sorted_values[upper] - sorted_values[lower]) * (position - lower)


def winner_metrics(pairs):
    matrix = Counter((gold, verdict) for gold, verdict in pairs if verdict in LABELS)
    covered = sum(matrix.values())
    correct = sum(matrix[label, label] for label in LABELS)
    kappa = None
    if covered:
        expected = sum(
            sum(matrix[label, verdict] for verdict in LABELS)
            * sum(matrix[gold, label] for gold in LABELS)
            for label in LABELS
        )
        if expected != covered ** 2:
            kappa = (correct * covered - expected) / (covered ** 2 - expected)
    return correct, covered, kappa, matrix


def bootstrap_intervals(pairs):
    generator = random.Random(1729)
    accuracies = []
    kappas = []
    for _ in range(2000):
        sample = generator.choices(pairs, k=len(pairs))
        correct, _, kappa, _ = winner_metrics(sample)
        accuracies.append(correct / len(sample))
        if kappa is not None:
            kappas.append(kappa)
    accuracies.sort()
    kappas.sort()
    return (
        (percentile(accuracies, 0.025), percentile(accuracies, 0.975)),
        (percentile(kappas, 0.025), percentile(kappas, 0.975)),
        len(kappas),
    )


def paired_winner_intervals(pairs):
    """Bootstrap differences between two verdicts on the same sampled questions."""
    generator = random.Random(1729)
    accuracies, kappas = [], []
    for _ in range(2000):
        sample = generator.choices(pairs, k=len(pairs))
        current_correct, _, current_kappa, _ = winner_metrics([(gold, current) for gold, current, _ in sample])
        reference_correct, _, reference_kappa, _ = winner_metrics([(gold, reference) for gold, _, reference in sample])
        accuracies.append((current_correct - reference_correct) / len(sample))
        if current_kappa is not None and reference_kappa is not None:
            kappas.append(current_kappa - reference_kappa)
    accuracies.sort()
    kappas.sort()
    return (
        (percentile(accuracies, 0.025), percentile(accuracies, 0.975)),
        (percentile(kappas, 0.025), percentile(kappas, 0.975)) if len(kappas) >= 1900 else None,
        len(kappas),
    )


def format_value(value, format_spec=""):
    return "N/A" if value is None else format(value, format_spec)


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def fraction(numerator, denominator):
    return f"{numerator}/{denominator} ({format_value(ratio(numerator, denominator), '.2%')})"


def winner_report(rows, manifest):
    lines, stats = [], {}
    legacy = manifest["mode"] == "baseline" and manifest.get("split") != "holdout"
    for field in GOLD_FIELDS if legacy else ("consensus.winner",):
        pairs = [(manifest["gold"][str(row["id"])][field], row["winner"]) for row in rows]
        correct, covered, kappa, matrix = winner_metrics(pairs)
        stats[field] = (ratio(correct, len(pairs)), kappa, covered)
        lines += [
            f"## Эталон `{field}`", "",
            f"- Строгая Accuracy — {fraction(correct, len(pairs))}.",
            f"- κ Коэна — {format_value(kappa, '.6f')} на {covered} парах.",
            f"- Покрытие — {fraction(covered, len(pairs))}.",
        ]
        if pairs:
            accuracy_ci, kappa_ci, valid_draws = bootstrap_intervals(pairs)
            lines += [
                f"- 95% bootstrap Accuracy — {accuracy_ci[0]:.2%} … {accuracy_ci[1]:.2%}.",
                f"- 95% bootstrap κ — {format_value(kappa_ci[0], '.3f')} … "
                f"{format_value(kappa_ci[1], '.3f')} ({valid_draws}/2000)."
                if valid_draws >= 1900 else f"- 95% bootstrap κ — N/A ({valid_draws}/2000 определены).",
            ]
        lines += ["", "| Эталон / прогноз | A | B | Ничья |", "|---|---:|---:|---:|"]
        for label, name in zip(LABELS, ("A", "B", "Ничья")):
            counts = " | ".join(str(matrix[label, verdict]) for verdict in LABELS)
            lines.append(f"| {name} | {counts} |")
        lines.append("")
    return lines, stats
