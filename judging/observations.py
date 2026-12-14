"""Read-only views of archived and live batches. Costs come only from the attempt journal."""

import json
from collections import Counter, defaultdict
from statistics import mean

from judging import holdout
from judging.common import ROOT, digest
from judging.currency import rubles
from judging.metrics import percentile, ratio, winner_metrics
from judging.replay import trace_id
from judging.report import rows_from_checkpoints
from judging.rubric.report import diagnostic_passed, rubric_metrics
from judging.storage import LocalStore, read_checkpoints
from judging.telemetry import journal_lines


def distribution(values):
    data = sorted(v for v in values if v is not None)
    return {
        "N": len(data),
        "Среднее": mean(data) if data else None,
        "P50": percentile(data, 0.5),
        "P95": percentile(data, 0.95),
        "Макс.": max(data, default=None),
    }


def trace_problem(events, checkpoint, status, mode):
    """Check the trace tree and match physical requests against the durable log."""
    spans = [s for s in events if s["name"] != "export.error"]
    index = {s["span_id"]: s for s in spans}
    roots = [s for s in spans if s["name"] == "judge.evaluate_pair"]
    if len(roots) != 1 or roots[0]["span_id"] != checkpoint.get("span_id"):
        return "Отсутствует или не совпадает корень трейса"
    root = roots[0]
    if root.get("parent_span_id") is not None or len(index) != len(spans):
        return "Нарушена уникальность корня или ID спанов"
    children = defaultdict(list)
    for span in spans:
        children[span.get("parent_span_id")].append(span)
    pending = [root]
    connected = 0
    while pending:
        parent = pending.pop()
        connected += 1
        pending.extend(children[parent["span_id"]])
    if connected != len(spans):
        return "Потеряна связь с родительским спаном"
    final = [s for s in spans if s["name"] in ("judge.evaluate_pair", "judge.resume")][-1]
    if not status or final.get("termination") != status:
        return "Нет подтверждения завершения пары"
    required = {"input.validate", "context.build", "state.restore", "judge.compare", "judge.resolve", "result.persist"}
    if mode == "rubric":
        required.add("rules.load")
    missing = required - {s["name"] for s in children[final["span_id"]]}
    if missing:
        return "Нет этапов " + ", ".join(sorted(missing))
    requests = [s for s in spans if s["name"] == "openai.request"]
    calls = checkpoint["attempts"]
    if not calls or len(requests) != len(calls):
        return "Число запросов отличается от журнала попыток"
    for request, call in zip(requests, calls):
        if (request["span_id"] != call.get("request_span_id")
                or request.get("number") != call["number"] or request.get("stage") != call["stage"]
                or index[request["parent_span_id"]]["name"] != "judge." + call["stage"]):
            return "Запрос не соответствует этапу или попытке"
        if not any(s["name"] == "attempt.persist" and s.get("input.value") == call["number"]
                   and s.get("output.value") == "finished" for s in children[request["parent_span_id"]]):
            return "Нет подтверждения записи результата попытки"
        steps = {s["name"] for s in children[request["span_id"]]}
        if "attempt.persist" not in steps or ("http_status" in call and "response.parse" not in steps):
            return "Нет записи попытки или разбора HTTP-ответа"
        if call.get("raw_verdict") is not None and "response.validate" not in steps:
            return "Нет проверки ответа"
    return None


def read_run(path):
    store = LocalStore(path)
    m = json.loads(store.read("manifest.json"))
    outcome = json.loads(store.read("outcome.json") or "{}")
    checkpoints = read_checkpoints(store, map(int, m["gold"]))
    rows, _ = rows_from_checkpoints(m, checkpoints)
    source = (
        holdout.frozen_source(holdout.FOLDER)
        if m.get("split") == "holdout"
        else (ROOT / "eval.jsonl").read_bytes()
    )
    categories = (
        {r["id"]: r.get("category") for r in map(json.loads, source.splitlines())}
        if (digest(source) == m["dataset_sha256"])
        else {}
    )
    traces = defaultdict(list)
    broken = 0
    for line in journal_lines(path):
        try:
            event = json.loads(line)
            if event["run_id"] != m["run_id"]:
                continue
            if (
                not isinstance(event["name"], str)
                or not isinstance(event["trace_id"], str)
                or not isinstance(event.get("span_id"), str)
                or not isinstance(event.get("parent_span_id"), (str, type(None)))
                or "case_id" not in event
                or (
                    event["name"] != "export.error"
                    and (
                        not isinstance(event["start_ns"], int)
                        or not isinstance(event["end_ns"], int)
                        or event["end_ns"] < event["start_ns"]
                        or not isinstance(event["duration_s"], (int, float))
                    )
                )
            ):
                broken += 1
                continue
            traces[event["trace_id"]].append(event)
        except (ValueError, KeyError, TypeError):
            broken += 1
    for row in rows:
        i = row["id"]
        row.update(category=categories.get(i) or "N/A", calls=[], spans=[], errors=[], trace_id=None, e2e=None)
        if i not in checkpoints:
            continue
        cp = checkpoints[i]
        tid = trace_id(m, cp)
        events = sorted((s for s in traces[tid] if s["case_id"] == i), key=lambda s: s.get("start_ns", 0))
        roots = [s for s in events if s["name"] in ("judge.evaluate_pair", "judge.resume")]
        calls = cp["attempts"]
        errors = [a["error_code"] for a in calls if a.get("error_code")]
        row.update(
            trace_id=tid,
            calls=calls,
            spans=events,
            reconstructed="trace_id" not in cp and (path / "attempts.jsonl").exists(),
            errors=sorted(set(errors + [v for v in (row["reason_code"], row["error_code"]) if v])),
        )
        if row["reconstructed"]:
            continue
        row["trace_problem"] = trace_problem(events, cp, row["status"], m["mode"])
        if not row["trace_problem"]:
            row["e2e"] = (roots[-1]["end_ns"] - roots[0]["start_ns"]) / 1e9
    return m, outcome, rows, broken


def cost(calls):
    known = [a["cost_usd"] for a in calls if "cost_usd" in a]
    return rubles(sum(known)) if known or not calls else None


def aggregate(m, rows):
    domain = [r for r in rows if r["status"] != "skipped"]
    n = len(domain)
    calls = [a for r in domain for a in r["calls"]]
    returned = [a for a in calls if a.get("model_response", a.get("http_status") == 200)]
    retry = [a for a in calls if a["kind"] != "initial"]
    arb = [a for a in calls if a["stage"] == "arbitration"]
    statuses = Counter(r["status"] for r in domain)
    errors = Counter(a["error_code"] for a in calls if a.get("error_code"))
    reasons = Counter(r["reason_code"] for r in domain if r["reason_code"])
    pairs = [(m["gold"][str(r["id"])]["consensus.winner"], r["winner"]) for r in domain]
    correct, covered, kappa, matrix = winner_metrics(pairs)
    accuracy = ratio(correct, n)
    valid = ratio(sum(not a.get("error_code") for a in returned), len(returned))
    rubric = m["mode"] == "rubric"
    checks = {"coverage": (ratio(covered, n), 0.95, "min")}
    if m.get("diagnostics"):
        checks = {
            f"№{r['id']}": (int(diagnostic_passed(r)) if r["status"] else None, 1, "min")
            for r in domain
        }
    elif rubric and n:
        # Keep the report's definitions. Regression on a slice needs the same case IDs.
        _, checks = rubric_metrics(domain, {**m, "references": {}}, (accuracy, kappa, covered), valid, None)
        checks.pop("skipped")
        size, skipped = (30, 3) if m.get("split") == "holdout" else (150, 15)
        if len(rows) == size:
            checks["skipped"] = (float(len(rows) - n == skipped), 1, "min")
        experts = [(m["gold"][str(r["id"])]["expert_1"], m["gold"][str(r["id"])]["expert_2"]) for r in domain]
        checks["human_agreement"] = (
            winner_metrics(experts)[2] if all(x and y for x, y in experts) else None,
            0.75,
            "min",
        )
        baseline = m.get("reference_winners", {}).get("baseline", {})
        if all(str(r["id"]) in baseline for r in domain):
            base = mean(baseline[str(r["id"])] == g for r, (g, _) in zip(domain, pairs))
            checks["regression.baseline"] = (accuracy - base, -0.05, "min")
    total = cost(calls)
    counts = [len(r["calls"]) for r in domain]
    steps = [len({a["stage"] for a in r["calls"]}) for r in domain]
    latency = {
        "HTTP": [a.get("http_latency_s", a.get("latency_s")) for a in calls],
        "TTFT": [a.get("ttft_s") for a in calls],
        "E2E": [r["e2e"] for r in domain],
    }
    if not m.get("diagnostics"):
        checks["HTTP.P95.s"] = (distribution(latency["HTTP"])["P95"], 10.85, "max")
    stages = defaultdict(list)
    for r in domain:
        for s in r["spans"]:
            if "duration_s" in s:
                stages[s["name"]].append(s["duration_s"])
    for stage in sorted({a["stage"] for a in calls}):
        stages["HTTP." + stage] = [
            a.get("http_latency_s", a.get("latency_s")) for a in calls if a["stage"] == stage
        ]
    usage = [a.get("usage", {}) for a in calls]
    summary = {
        "Пар": n - statuses[None],
        "Пропуски": len(rows) - n,
        "Без результата": statuses[None],
        "Accuracy": accuracy,
        "κ": kappa,
        "Coverage": ratio(covered, n),
        "Формат": valid,
        "₽": total,
        "₽/пара": ratio(total, n - statuses[None]) if total is not None else None,
        "₽/ok": ratio(total, covered) if total is not None else None,
        "₽ арбитраж": cost(arb),
        "₽ повторы": cost(retry),
        "Без цены": sum("cost_usd" not in a for a in calls),
        "Вызовы": len(calls),
        "Повторы": len(retry),
        "Вход": sum(u.get("prompt_tokens", 0) for u in usage),
        "Выход": sum(u.get("completion_tokens", 0) for u in usage),
    }
    for label, key, field in (
        ("Reasoning", "completion_tokens_details", "reasoning_tokens"),
        ("Кэш", "prompt_tokens_details", "cached_tokens"),
    ):
        values = [u[key][field] for u in usage if field in (u.get(key) or {})]
        summary[label] = sum(values) if values else None
    rates = {
        "unresolved": ratio(statuses["unresolved"], n),
        "eval_error": ratio(statuses["eval_error"], n),
        "На разбор": ratio(statuses["unresolved"] + statuses["eval_error"], n),
        "Арбитраж": ratio(sum(bool(r.get("arbitration")) for r in domain), n) if rubric else None,
        "Лимит попыток": ratio(sum(v >= (9 if rubric else 5) for v in counts), n),
        "Отказ модели": ratio(errors["MODEL_REFUSAL"], len(returned)),
        "OUTPUT_LIMIT": ratio(errors["OUTPUT_LIMIT"], len(returned)),
        "Невалидные": 1 - valid if valid is not None else None,
        "Повторы": ratio(len(retry), len(calls)),
        "Ошибки API/сети": ratio(
            sum(
                not a.get("model_response", a.get("http_status") == 200) and a.get("state") == "finished"
                for a in calls
            ),
            len(calls),
        ),
        "Инструменты": None,
    }
    measured = [r for r in domain if r["status"] and not r.get("reconstructed")]
    return {
        "trace_coverage": ratio(sum(r["e2e"] is not None for r in measured), len(measured)),
        "summary": summary,
        "checks": checks,
        "matrix": matrix,
        "errors": errors,
        "reasons": reasons,
        "rates": rates,
        "latency": latency,
        "stages": stages,
        "counts": counts,
        "steps": steps,
        "calls": calls,
    }
