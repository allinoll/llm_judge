"""Blind annotation, reconciliation and freezing of the separate synthetic holdout."""

import argparse
import csv
import json
from pathlib import Path

from judging.api import OpenAIAPI
from judging.common import ROOT, SIDES, digest
from judging.dataset import load_cases
from judging.metrics import winner_metrics
from judging.rubric.judge import CODES, CRITERIA, RubricJudge, select_winner, total

FOLDER = ROOT / "holdout"
IDS = range(153, 183)
SOURCE_SHA = "9e59b5098a9c8f13267b7518bc234293899e9a757311ac33d3482f79aa876044"
FIELDS = ["id", "позиция", "вопрос", "ответ", "правила", *CRITERIA, "code", "обоснование"]
EXPERTS = ("expert_1", "expert_2")


def inputs(folder):
    source = (folder / "holdout.jsonl").read_bytes()
    if digest(source) != SOURCE_SHA:
        raise ValueError("Изменены исходные пары holdout")
    cases = load_cases(source, IDS, rubric=True)
    judge = RubricJudge(OpenAIAPI(), ROOT / "rules/ozon-ru-v0.3.json")
    return cases, judge


def forms(cases, judge, expert):
    for case in cases:
        if case["type"] == "вне_домена":
            continue
        keys = judge.rules_for(case)
        rules = "\n".join(f"{k} — {judge.bundle['rules'][k]['text']}" for k in keys)
        reverse = (case["id"] % 2 == 0) != (expert == "expert_2")
        for position, side in zip(("X", "Y"), SIDES[::-1] if reverse else SIDES):
            yield (case["id"], side), [str(case["id"]), position, case["query"], case["answer_" + side[-1]], rules]


def write_form(path, header, rows):
    with path.open("x", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file, delimiter=";")
        writer.writerow(header)
        for row in rows:
            writer.writerow(row + [""] * (len(header) - len(row)))


def read_form(path, header, expected):
    if not expected:
        return {}
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.reader(file, delimiter=";")
        if next(reader, None) != header:
            raise ValueError(f"{path.name}: изменены столбцы")
        rows = list(reader)
    if len(rows) != len(expected):
        raise ValueError(f"{path.name}: ожидалось строк {len(expected)}")
    scores = {}
    for row, (key, fixed) in zip(rows, expected):
        where = f"{path.name}, №{key[0]}, {fixed[1]}"
        if len(row) != len(header) or [v.replace("\r\n", "\n") for v in row[:-5]] != fixed:
            raise ValueError(f"{where}: изменён вход или порядок строк")
        *values, code, note = [v.strip() for v in row[-5:]]
        if any(v not in ("0", "1", "2") for v in values) or code not in ("-", *CODES):
            raise ValueError(f"{where}: нужны оценки 0–2 и код -, C1, C2 или C3")
        critical = code != "-"
        if critical and (values[1] != "0" or not note):
            raise ValueError(f"{where}: при критическом нарушении нужны policy=0 и обоснование")
        if critical and not any(line.split(" — ")[0] in note for line in fixed[4].splitlines() if " — " in line):
            raise ValueError(f"{where}: укажите ID правила в обосновании")
        if path.name == "consensus.csv" and not note:
            raise ValueError(f"{where}: объясните согласованное решение")
        score = dict(zip(CRITERIA, map(int, values)))
        score.update(critical_error=critical, critical_code=code if critical else None)
        scores[key] = {**score, "total": total(score)}
    return scores


def label(score):
    return " / ".join([*(str(score[c]) for c in CRITERIA), score["critical_code"] or "-"])


def reconcile(folder, freeze=False):
    cases, judge = inputs(folder)
    first, second = [read_form(folder / f"{e}.csv", FIELDS, list(forms(cases, judge, e))) for e in EXPERTS]
    conflicts = []
    for key, fields in forms(cases, judge, "consensus"):
        if first[key] != second[key]:
            conflicts.append((key, [fields[0], key[1], *fields[2:], label(first[key]), label(second[key])]))
    header = ["id", "сторона", *FIELDS[2:5], *EXPERTS, *FIELDS[-5:]]
    target = folder / "consensus.csv"
    if not freeze:
        if conflicts:
            write_form(target, header, [fields for _, fields in conflicts])
        print("Сторон с расхождениями:", len(conflicts))
        return
    agreed = first | read_form(target, header, conflicts)
    save_frozen(folder, cases, judge, dict(zip(EXPERTS, (first, second))), agreed)


def team_scores(folder, cases, judge):
    return read_form(folder / "team.csv", FIELDS, list(forms(cases, judge, "expert_1")))


def save_frozen(folder, cases, judge, individual, agreed):
    pairs = []
    for case in cases:
        if case["type"] == "вне_домена":
            continue
        annotations = case["human_annotations"]
        for name, data in {**individual, "consensus": agreed}.items():
            scores = {s: data[case["id"], s] for s in SIDES}
            annotations[name] = {"scores": scores, "winner": select_winner(scores)}
        judge.gold_for(case)
        if individual:
            pairs.append(tuple(annotations[e]["winner"] for e in EXPERTS))
        else:
            annotations["protocol"] = "team_consensus"
    output = folder / "frozen.jsonl"
    checksum = folder / "frozen.sha256"
    if output.exists() or checksum.exists():
        raise ValueError("Замороженный набор уже существует")
    data = "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cases).encode()
    with output.open("xb") as file:
        file.write(data)
    with checksum.open("x") as file:
        file.write(digest(data) + "  frozen.jsonl\n")
    print("SHA-256", digest(data), "κ экспертов", winner_metrics(pairs)[2] if pairs else "N/A")


def frozen_source(folder):
    source = (folder / "frozen.jsonl").read_bytes()
    if (folder / "frozen.sha256").read_text().strip() != digest(source) + "  frozen.jsonl":
        raise ValueError("Нарушена контрольная сумма holdout")
    original, judge = inputs(folder)
    cases = load_cases(source, IDS, rubric=True)
    if len(source.splitlines()) != len(cases):
        raise ValueError("Изменился размер holdout")
    team = any(c["human_annotations"].get("protocol") == "team_consensus" for c in cases)
    agreed = team_scores(folder, original, judge) if team else {}
    for case, base in zip(cases, original):
        if {**case, "human_annotations": {}} != base:
            raise ValueError("Изменены входные поля holdout")
        if case["type"] != "вне_домена":
            gold = judge.gold_for(case)
            if team:
                annotations = case["human_annotations"]
                if (set(annotations) != {"consensus", "protocol"}
                        or annotations["protocol"] != "team_consensus"
                        or gold["scores"] != {s: agreed[case["id"], s] for s in SIDES}):
                    raise ValueError("Разметка расходится с team.csv")
                continue
            if not all(gold[e] in (*SIDES, "tie") for e in EXPERTS):
                raise ValueError("Отсутствуют оценки экспертов")
            for expert in EXPERTS:
                judge.gold_for({**case, "human_annotations": {"consensus": case["human_annotations"][expert]}})
    return source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("forms", "merge", "freeze", "freeze-team", "check"))
    parser.add_argument("--folder", type=Path, default=FOLDER)
    args = parser.parse_args()
    try:
        cases, judge = inputs(args.folder)
        if args.action == "forms":
            for expert in EXPERTS:
                write_form(args.folder / f"{expert}.csv", FIELDS, [v for _, v in forms(cases, judge, expert)])
        elif args.action == "freeze-team":
            save_frozen(args.folder, cases, judge, {}, team_scores(args.folder, cases, judge))
        elif args.action == "check":
            print("SHA-256", digest(frozen_source(args.folder)))
        else:
            reconcile(args.folder, args.action == "freeze")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
