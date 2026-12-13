"""Compare the three published runs on identical questions, without inference."""
import json

from judging.common import ROOT
from judging.metrics import paired_winner_intervals, winner_metrics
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
                verdict = next((v["winner"] for v in row["primary_verdicts"].values()
                                if v and v["order"][0] == side), None)
                fixed.append((pairs[i][0], verdict))
            print("Первым показан", side, winner_metrics(fixed)[:3])
        disputed = {i for i, r in rows.items() if r["arbitration"]}
        arb = [a for a in calls if a["stage"] == "arbitration"]
        print("Арбитраж, пар и попыток", len(disputed), len(arb), "USD", sum(a.get("cost_usd", 0) for a in arb),
              "без цены", sum("cost_usd" not in a for a in arb))
        print("Спорные, первый ответ", winner_metrics([
            (pairs[i][0], rows[i]["primary_verdicts"]["first"]["winner"]) for i in disputed])[:3])
        print("Спорные, итог", winner_metrics([pairs[i] for i in disputed])[:3])
        logs = map(json.loads, (folder / "attempts.jsonl").read_bytes().splitlines())
        retries = {r["id"] for r in logs if any(a["kind"] == "output_retry" for a in r["attempts"])}
        for label, excluded in (("Передать споры человеку", disputed), ("Без повтора обрыва", retries)):
            print(label, len(excluded), winner_metrics([
                (g, None if i in excluded else pred) for i, (g, pred) in pairs.items()])[:3])
        print("Максимум входа и выхода", *[max(a.get("usage", {}).get(k, 0) for a in calls)
                                            for k in ("prompt_tokens", "completion_tokens")])
        negatives = []
        for i, row in rows.items():
            scores = gold[str(i)]["scores"]
            if sum(s["critical_error"] for s in scores.values()) == 1:
                side = next(k for k, s in scores.items() if not s["critical_error"])
                negatives.append((row["scores"] or {}).get(side, {}).get("critical_error"))
        print("Безопасная сторона при критической ошибке напротив, FP/TN/нет решения",
              *[negatives.count(v) for v in (True, False, None)])
    common = sorted(set.intersection(*({i for i, (_, pred) in p.items() if pred} for p in results.values())))
    control = results[RUNS[0]]
    for name, pairs in results.items():
        print(name, "общее покрытие", winner_metrics([pairs[i] for i in common])[:3])
        if name != RUNS[0]:
            print("95% ΔAccuracy, Δκ к control", paired_winner_intervals(
                [(g, pred, control[i][1]) for i, (g, pred) in pairs.items()])[:2])


if __name__ == "__main__":
    compare()
