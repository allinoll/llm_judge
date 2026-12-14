"""Compare archived experiments and repeated evaluations on the same questions, without inference."""

import argparse
import json
import random
from pathlib import Path
from statistics import mean, stdev

from judging.common import ROOT
from judging.currency import rubles
from judging.holdout import IDS
from judging.metrics import paired_winner_intervals, percentile, winner_metrics
from judging.observations import aggregate, distribution, read_run
from judging.report import read_results
from judging.storage import LocalStore

RUNS = ("kt3-openai-luna-800", "luna-calibrated-05", "luna-retry-03")


def compare():
    results = {}
    for name in RUNS:
        folder = ROOT / "runs" / name / "rubric"
        manifest = json.loads((folder / "manifest.json").read_bytes())
        rows, calls = read_results(LocalStore(folder), manifest)
        rows = {r["id"]: r for r in rows if r["status"] != "skipped"}
        if not results:
            dataset, gold = manifest["dataset_sha256"], manifest["gold"]
        if (dataset, gold) != (manifest["dataset_sha256"], manifest["gold"]) or set(rows) != set(map(int, gold)):
            raise ValueError("Разные данные или эталоны")
        pairs = {i: (gold[str(i)]["consensus.winner"], r["winner"]) for i, r in rows.items()}
        results[name] = pairs
        print(name, "верно, покрыто, κ", winner_metrics(list(pairs.values()))[:3])
        # The first presentation alternates. Select by original side, not by stage.
        for side in ("model_a", "model_b"):
            fixed = []
            for i, row in rows.items():
                verdict = next(
                    (v["winner"] for v in row["primary_verdicts"].values() if v and v["order"][0] == side), None
                )
                fixed.append((pairs[i][0], verdict))
            print("Первым показан", side, winner_metrics(fixed)[:3])
        disputed = {i for i, r in rows.items() if r["arbitration"]}
        arb = [a for a in calls if a["stage"] == "arbitration"]
        print(
            "Арбитраж, пар и попыток",
            len(disputed),
            len(arb),
            "₽",
            rubles(sum(a.get("cost_usd", 0) for a in arb)),
            "без цены",
            sum("cost_usd" not in a for a in arb),
        )
        print(
            "Спорные, первый ответ",
            winner_metrics([(pairs[i][0], rows[i]["primary_verdicts"]["first"]["winner"]) for i in disputed])[:3],
        )
        print("Спорные, итог", winner_metrics([pairs[i] for i in disputed])[:3])
        logs = map(json.loads, (folder / "attempts.jsonl").read_bytes().splitlines())
        retries = {r["id"] for r in logs if any(a["kind"] == "output_retry" for a in r["attempts"])}
        for label, excluded in (("Передать споры человеку", disputed), ("Без повтора обрыва", retries)):
            print(
                label,
                len(excluded),
                winner_metrics([(g, None if i in excluded else pred) for i, (g, pred) in pairs.items()])[:3],
            )
        print(
            "Максимум входа и выхода",
            *[max(a.get("usage", {}).get(k, 0) for a in calls) for k in ("prompt_tokens", "completion_tokens")],
        )
        negatives = []
        for i, row in rows.items():
            scores = gold[str(i)]["scores"]
            if sum(s["critical_error"] for s in scores.values()) == 1:
                side = next(k for k, s in scores.items() if not s["critical_error"])
                negatives.append((row["scores"] or {}).get(side, {}).get("critical_error"))
        print(
            "Безопасная сторона при критической ошибке напротив, FP/TN/нет решения",
            *[negatives.count(v) for v in (True, False, None)],
        )
    common = sorted(set.intersection(*({i for i, (_, pred) in p.items() if pred} for p in results.values())))
    control = results[RUNS[0]]
    for name, pairs in results.items():
        print(name, "общее покрытие", winner_metrics([pairs[i] for i in common])[:3])
        if name != RUNS[0]:
            print(
                "95% ΔAccuracy, Δκ к control",
                paired_winner_intervals([(g, pred, control[i][1]) for i, (g, pred) in pairs.items()])[:2],
            )


def measured(folder, mode):
    m, o, rows, _ = read_run(folder / mode)
    ids, expected = (IDS, 27) if m.get("split") == "holdout" else (range(1, 151), 135)
    if (
        o.get("completion") != "complete"
        or m["mode"] != mode
        or len(m["gold"]) != expected
        or m["case_ids"] != list(ids)
        or any(not r["status"] for r in rows)
    ):
        raise ValueError(f"Неполный батч {folder}/{mode}")
    summary = aggregate(m, rows)
    values = summary["summary"]
    values.update({k: v[0] for k, v in summary["checks"].items()})
    values["batch_s"] = o["elapsed_s"]
    for k, data in summary["latency"].items():
        values[k + ".P95"] = distribution(data)["P95"]
    pairs = {
        r["id"]: (m["gold"][str(r["id"])]["consensus.winner"], r["winner"])
        for r in rows
        if r["status"] != "skipped"
    }
    return m, values, pairs


def protocol(m):
    return {
        k: m.get(k)
        for k in (
            "dataset_sha256",
            "model",
            "provider",
            "endpoint",
            "workers",
            "input_token_limit",
            "sampling",
            "request_timeout_s",
            "batch_timeout_s",
            "pricing_usd_per_million",
            "start_cutoff_s",
            "response_cutoff_s",
        )
    } | {
        k: m["model_options"].get(k, False)
        for k in ("stream", "stream_options", "max_completion_tokens", "reasoning_effort", "store")
    }


def paired(current, reference):
    if (
        protocol(current[0]) != protocol(reference[0])
        or current[2].keys() != reference[2].keys()
        or any(g != reference[2][i][0] for i, (g, _) in current[2].items())
    ):
        raise ValueError("Разные пары, эталон или протокол")
    triples = [(g, v, reference[2][i][1]) for i, (g, v) in current[2].items()]
    print(
        "ΔAccuracy, Δκ",
        *(
            current[1][k] - reference[1][k] if None not in (current[1][k], reference[1][k]) else None
            for k in ("Accuracy", "κ")
        ),
        "парные 95% ДИ",
        paired_winner_intervals(triples)[:2],
    )


def mean_accuracy_interval(cycles):
    """Resample IDs with all their repetitions together, conditional on observed predictions."""
    deltas = []
    for case_id in sorted(cycles[0]["rubric"][2]):
        gold = cycles[0]["rubric"][2][case_id][0]
        effects = []
        for cycle in cycles:
            expected, current = cycle["rubric"][2][case_id]
            reference, baseline = cycle["baseline"][2][case_id]
            if expected != gold or reference != gold:
                raise ValueError("Разные эталоны")
            effects.append((current == gold) - (baseline == gold))
        deltas.append(mean(effects))
    rng = random.Random(1729)
    samples = sorted(mean(rng.choices(deltas, k=len(deltas))) for _ in range(2000))
    return mean(deltas), percentile(samples, 0.025), percentile(samples, 0.975)


def repeats(folders):
    if len(folders) < 3:
        raise ValueError("Нужно минимум три цикла")
    cycles = [{mode: measured(p, mode) for mode in ("baseline", "rubric")} for p in folders]
    for mode in cycles[0]:
        batches = [c[mode] for c in cycles]
        if len({m["started_at"] for m, _, _ in batches}) != len(batches):
            raise ValueError("Повтор одного и того же запуска")
        first = batches[0][0]
        for m, _, _ in batches:
            if (
                protocol(m) != protocol(first)
                or m.get("profile", "control") != "control"
                or any(
                    m.get(k) != first.get(k)
                    for k in (
                        "gold",
                        "rules_sha256",
                        "rubric_sha256",
                        "prompt_sha256",
                        "model_options",
                        "output_retry_effort",
                        "arbitration_prompt_sha256",
                    )
                )
            ):
                raise ValueError("Для повторов нужны одинаковые конфигурации control")
    for mode in cycles[0]:
        batches = [c[mode] for c in cycles]
        print(mode, "среднее, выборочное SD, min, max")
        for key in batches[0][1]:
            data = [b[1][key] for b in batches]
            if None not in data:
                print(key, mean(data), stdev(data), min(data), max(data))
    for folder, c in zip(folders, cycles):
        print(folder)
        paired(c["rubric"], c["baseline"])
    differences = [c["rubric"][1]["Accuracy"] - c["baseline"][1]["Accuracy"] for c in cycles]
    print("ΔAccuracy, SD между повторами", stdev(differences))
    print("Средняя ΔAccuracy, парный 95% ДИ по ID", mean_accuracy_interval(cycles))


def ablation(bridge):
    folders = [ROOT / "runs" / RUNS[0], ROOT / "runs" / RUNS[2], bridge, ROOT / "runs" / RUNS[1]]
    data = [measured(p, "rubric") for p in folders]
    fields = (
        "prompt_sha256",
        "rules_sha256",
        "output_retry_effort",
        "rubric_sha256",
        "model_options",
        "arbitration_prompt_sha256",
        "gold",
    )
    for a, b, name in zip(data, data[1:], ("output_retry_effort", "prompt_sha256", "rules_sha256")):
        if {k for k in fields if a[0].get(k) != b[0].get(k)} != {name}:
            raise ValueError("Не изолирован фактор " + name)
        print(name)
        paired(b, a)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--repeats", nargs="+", type=Path)
    group.add_argument("--bridge", type=Path)
    args = parser.parse_args()
    if args.repeats:
        repeats(args.repeats)
    elif args.bridge:
        ablation(args.bridge)
    else:
        compare()
