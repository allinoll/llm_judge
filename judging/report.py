"""Read durable results and publish the common report and outcome."""

import asyncio
import json
import sys
import time

from judging.common import LABELS, SIDES, digest
from judging.currency import RATE_NOTE, rubles
from judging.metrics import (
    MIN_COVERAGE,
    format_value,
    fraction,
    percentile,
    ratio,
    winner_report,
)
from judging.rubric.judge import CRITERIA
from judging.rubric.report import (
    add_rubric_details,
    diagnostics_report,
    manual_review,
    review_queue,
    rubric_metrics,
)
from judging.storage import json_bytes, read_checkpoints


def read_results(store, manifest):
    checkpoints = read_checkpoints(store, (case_id for case_id in manifest["case_ids"]
                                           if str(case_id) in manifest["gold"]))
    return rows_from_checkpoints(manifest, checkpoints)


def rows_from_checkpoints(manifest, checkpoints):
    rows, attempts = [], []
    for case_id in manifest["case_ids"]:
        skip = str(case_id) not in manifest["gold"]
        checkpoint = checkpoints.get(case_id, {})
        log = checkpoint.get("attempts", [])
        attempts.extend(log)
        saved = checkpoint.get("result") or {}
        row = {
            "id": case_id, "status": "skipped" if skip else saved.get("status"),
            "winner": saved.get("winner"), "scores": saved.get("scores"),
            "justification": saved.get("justification"), "error_code": saved.get("error_code"),
            "reason_code": "OUT_OF_DOMAIN" if skip else saved.get("reason_code"),
        }
        if manifest["mode"] != "baseline":
            add_rubric_details(row, log, saved)
        rows.append(row)
    return rows, attempts


def read_reference(directory, manifest, label):
    reference = json.loads((directory / "manifest.json").read_bytes())
    if (reference.get("model") != manifest["model"]
            or reference.get("endpoint") != manifest["endpoint"]):
        raise ValueError(f"{label}: нужен ориентир на той же модели и API ({manifest['model']})")
    for key in ("stream", "stream_options", "max_completion_tokens", "reasoning_effort"):
        default = False if key == "stream" else None
        if reference["model_options"].get(key, default) != manifest["model_options"].get(key, default):
            raise ValueError(f"{label}: отличается параметр {key}")
    if reference.get("input_token_limit") != manifest["input_token_limit"]:
        raise ValueError(f"{label}: отличается лимит входа")
    if reference.get("dataset_sha256") != manifest["dataset_sha256"]:
        raise ValueError(f"{label}: хеш датасета не совпадает с текущим прогоном")
    for case_id, gold in manifest["gold"].items():
        if reference.get("gold", {}).get(case_id, {}).get("consensus.winner") != gold["consensus.winner"]:
            raise ValueError(f"{label}: расходится эталон consensus.winner для ID {case_id}")
    if label == "baseline" and reference.get("mode") != "baseline":
        raise ValueError("Ориентир baseline должен быть прогоном в режиме baseline")
    outcome = json.loads((directory / "outcome.json").read_bytes())
    if outcome["completion"] != "complete" or outcome["quality"] != "pass":
        raise ValueError(f"{label}: нужен завершённый ориентир со статусом complete/pass")
    for key in ("temperature", "seed"):
        if reference["model_options"].get(key) != manifest["model_options"].get(key):
            raise ValueError(f"{label}: не совпадает параметр {key}")
    if label == "accepted" and (
        reference.get("mode") != "rubric" or reference.get("rules_sha256") != manifest["rules_sha256"]
    ):
        raise ValueError("Ориентир должен быть принятым прогоном с теми же правилами")
    raw = (directory / "results.jsonl").read_bytes()
    rows = {str(row["id"]): row for row in map(json.loads, raw.splitlines())}
    domain = manifest["gold"]
    if not domain or not all(rows.get(case_id, {}).get("status") in {"ok", "eval_error", "unresolved"}
                             for case_id in domain):
        raise ValueError(f"{label}: ориентир должен охватывать весь текущий контрольный набор")
    winners = {}
    for case_id in domain:
        row = rows[case_id]
        winner = row.get("winner")
        allowed = LABELS if row["status"] == "ok" else (None,)
        if winner not in allowed:
            raise ValueError(f"{label}: некорректный вердикт для кейса {case_id}")
        winners[case_id] = winner
    if label == "baseline":
        covered = sum(winner in LABELS for winner in winners.values())
        if covered / len(winners) < MIN_COVERAGE:
            raise ValueError(f"baseline: покрытие {fraction(covered, len(winners))} ниже {MIN_COVERAGE:.0%}")
    metadata = {
        "accuracy": sum(winners[i] == gold["consensus.winner"] for i, gold in domain.items()) / len(domain),
        "run_id": reference.get("run_id", directory.name), "model": reference["model"], "sha256": digest(raw),
    }
    return metadata, winners


def quality_status(checks, completion):
    failed = []
    pending = []
    for key, (value, threshold, direction) in checks.items():
        if value is None:
            pending.append(key)
        elif (direction == "min" and value < threshold) or (direction == "max" and value > threshold):
            failed.append(key)
    quality = ("pending" if completion != "complete" else
               "fail" if failed else "pending" if pending else "pass")
    return quality, failed, pending


def render_report(rows, attempts, manifest, elapsed, completion, review):
    mode = manifest["mode"]
    provider = manifest["provider"]
    rates = manifest["pricing_usd_per_million"]
    domain = [row for row in rows if row["status"] != "skipped"]
    skipped = len(rows) - len(domain)
    latencies = sorted(attempt.get("http_latency_s", attempt["latency_s"]) for attempt in attempts if "latency_s" in attempt)
    currency = "₽"
    costs = [attempt["cost_usd"] for attempt in attempts if "cost_usd" in attempt]
    unknown = len(attempts) - len(costs)
    responses = [a for a in attempts if a.get("model_response", a.get("http_status") == 200)]
    valid = sum(a.get("error_code") is None for a in responses)
    returned = sorted({a["response_model"] for a in attempts if a.get("response_model")})
    upstream = sorted({a["response_provider"] for a in attempts if isinstance(a.get("response_provider"), str)})
    fingerprints = sorted({a["system_fingerprint"] for a in attempts if a.get("system_fingerprint")})
    lines = [
        f"# Отчёт {manifest['model']}", "",
        f"- Прогон — `{manifest.get('run_id', 'N/A')}`.",
        f"- Режим — `{'baseline' if mode == 'baseline' else 'rubric'}`, провайдер — `{provider}`.",
        f"- Промпт — `{manifest.get('prompt_version', 'N/A')}`, reasoning — `{manifest['reasoning_effort']}`.",
        f"- SHA-256 набора — `{manifest.get('dataset_sha256', 'N/A')}`.",
        f"- Возвращённая модель — {', '.join(returned) or 'N/A'}, fingerprint — {', '.join(fingerprints) or 'N/A'}.",
        f"- Вход — {len(rows)}, в домене — {len(domain)}, пропущено — {skipped}.",
        f"- Валидный формат — {fraction(valid, len(responses))}.",
        f"- Ошибки HTTP — {sum(a.get('http_status', 0) >= 400 for a in attempts)}.",
        f"- Попытки API — {len(attempts)}, измерены {len(latencies)}.",
        (f"- P50 / P95 HTTP — {format_value(percentile(latencies, .50), '.3f')} / "
         f"{format_value(percentile(latencies, .95), '.3f')} с."),
        f"- Время батча — {format_value(elapsed, '.2f')} с.",
        (f"- Известный расход — {format_value(rubles(sum(costs)) if costs else None, '.6f')} {currency}. "
         f"Попыток с неизвестным расходом — {unknown}."),
    ]
    if manifest.get("output_retry_effort"):
        repairs = [a for a in attempts if a["kind"] == "output_retry"]
        lines += [
            f"- Профиль — `{manifest['profile']}`. После обрыва — `{manifest['output_retry_effort']}`.",
            (f"- Обрывы по лимиту — {sum(a.get('finish_reason') == 'length' for a in attempts)}. "
             f"Повторов после обрыва — {len(repairs)}."),
        ]
    if upstream:
        lines.append(f"- Маршрут провайдера — {', '.join(upstream)}.")
    lines.append(f"- Расход рассчитан по usage и ставкам манифеста. {RATE_NOTE}")
    output_limit = manifest["model_options"]["max_completion_tokens"]
    input_limit = manifest["input_token_limit"]
    if mode != "baseline":
        lines.append(f"- Комплект `{manifest['rules_version']}`, рубрика `{manifest['rubric_version']}`.")
    maximum = (input_limit * max(rates["input"], rates["cache_write"])
               + output_limit * rates["output"]) / 1_000_000
    lines.extend([
        f"- Лимит выхода с учётом рассуждений — {output_limit} токенов.",
        f"- Лимит полного входа — {input_limit} токенов.",
        f"- Верхняя оценка по сохранённому тарифу — {rubles(sum(costs) + unknown * maximum):.6f} {currency}.",
    ])
    lines.append("")
    winner_lines, stats = winner_report(domain, manifest)
    lines += winner_lines
    queue = None
    if mode == "baseline":
        _, _, covered = stats["consensus.winner"]
        checks = {"baseline_coverage": (ratio(covered, len(domain)), MIN_COVERAGE, "min")}
    elif manifest.get("diagnostics"):
        diagnostics, passed = diagnostics_report(rows)
        lines += diagnostics
        checks = {"diagnostics": (int(passed), 1, "min")}
    else:
        metrics, checks = rubric_metrics(domain, manifest, stats["consensus.winner"],
                                         ratio(valid, len(responses)), 1 if skipped else None)
        lines += metrics
        if manifest.get("split") == "holdout":
            lines.append("- Отдельная выборка holdout. Не заменяет контрольный батч.")
            checks["skipped"] = (int(len(rows) == 30 and skipped == 3), 1, "min")
        elif len(rows) != 150:
            checks = {"control_batch": (None, 1, "min")}
        if len(rows) == 150 and skipped != 15:
            checks["skipped"] = (0, 1, "min")
        if completion == "complete":
            queue = review_queue(domain, manifest)
            assessment, review_lines = manual_review(review, queue)
        else:
            assessment, review_lines = None, []
        checks["manual_review"] = (assessment, 1, "min")
        lines += ["", "## Ручное ревью", "", *(review_lines or ["- pending."])]
    quality, failed, pending = quality_status(checks, completion)
    lines[2:2] = [f"- completion — `{completion}`.", f"- quality — `{quality}`."]
    if failed or pending:
        lines += ["", f"- Нарушенные пороги — {', '.join(failed) or '—'}.",
                  f"- Ожидаемые проверки — {', '.join(pending) or '—'}."]
    lines += ["", "## Результаты", "",
              "| ID | Статус | Winner A/B | Ошибка / причина | Факт/регламент/тон → итог A/B | Safety alert | Правила A/B | Обоснование |",
              "|---:|---|---|---|---|---|---|---|"]
    for row in rows:
        scores = row["scores"]
        totals = " / ".join(
            "/".join(str(scores[side][key]) for key in CRITERIA)
            + f" → {scores[side]['total']}"
            + (f" ({scores[side]['critical_code']})" if scores[side]["critical_error"] else "")
            for side in SIDES
        ) if scores else "—"
        alert = ", ".join(side for side, value in (row.get("safety_alert") or {}).items() if value) or "—"
        evidence = row.get("evidence")
        rules = " / ".join(", ".join(evidence[side]["rule_ids"]) or "—" for side in SIDES) if evidence else "—"
        justification = (row["justification"] or "—").replace("|", "\\|").replace("\n", " ").replace("\r", " ")
        pri = row.get("primary_verdicts") or {}
        verdicts = " / ".join((pri.get(stage) or {}).get("winner") or "—" for stage in ("first", "swapped"))
        arbitration = (row.get("arbitration") or {}).get("winner") or "—"
        winner = (f"{row['winner'] or '—'} ({verdicts}, арб. {arbitration})" if pri else row["winner"] or "—")
        lines.append(f"| {row['id']} | {row['status'] or 'pending'} | {winner} | "
                     f"{row['error_code'] or row['reason_code'] or '—'} | {totals} | {alert} | {rules} | {justification} |")
    return ("\n".join(lines) + "\n").encode(), quality, queue


def report_status(report, completion, quality, elapsed):
    replacements = {
        "- completion": f"- completion — `{completion}`.",
        "- quality": f"- quality — `{quality}`.",
        "- Время батча": f"- Время батча — {format_value(elapsed, '.2f')} с.",
    }
    return ("\n".join(replacements.get(line.split(" — ", 1)[0], line)
                      for line in report.decode().splitlines()) + "\n").encode()


async def publish_report(store, local, manifest, *, final=None, forced_incomplete=False, review=None):
    rows, attempts = await asyncio.to_thread(read_results, store, manifest)
    if review is None:
        raw = await asyncio.to_thread(store.read, "manual_review.json")
        review = json.loads(raw) if raw is not None else None
    running = final is None and not forced_incomplete and "started_at" in manifest
    elapsed = (final or {}).get("elapsed_s", manifest.get("elapsed_s"))
    completion = "incomplete" if forced_incomplete or any(row["status"] is None for row in rows) else "complete"
    # A saved failure is binding, but a saved success cannot replace a missing result.
    if final is not None and final["completion"] != "complete":
        completion = "incomplete"
    if "started_at" in manifest and final is None:
        elapsed = max(0, time.time() - manifest["started_at"])
        if elapsed >= manifest["batch_timeout_s"]:
            completion = "incomplete"

    def write(name, data):
        store.write(name, data)
        if store is not local:
            local.write(name, data)

    def outcome(completion, quality, elapsed):
        return json_bytes({"run_id": manifest.get("run_id"), "completion": completion,
                           "quality": quality, "elapsed_s": elapsed})

    report, quality, queue = await asyncio.to_thread(render_report, rows, attempts, manifest,
                                                      elapsed, completion, review)
    try:
        results = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode()
        await asyncio.to_thread(write, "results.jsonl", results)
        if queue is not None:
            await asyncio.to_thread(write, "review_queue.json", json_bytes({**queue, "queue_sha256": digest(queue)}))
            if review is not None:
                await asyncio.to_thread(write, "manual_review.json", json_bytes(review))
        if store is not local:
            await asyncio.to_thread(local.write, "manifest.json", json_bytes(manifest))
        await asyncio.to_thread(write, "report.md", report)
        if running:
            elapsed = max(0, time.time() - manifest["started_at"])
            if elapsed >= manifest["batch_timeout_s"]:
                completion, quality = "incomplete", "pending"
            await asyncio.to_thread(write, "report.md", report_status(report, completion, quality, elapsed))
        await asyncio.to_thread(write, "outcome.json", outcome(completion, quality, elapsed))
        if running and completion == "complete" and time.time() - manifest["started_at"] >= manifest["batch_timeout_s"]:
            elapsed = time.time() - manifest["started_at"]
            completion, quality = "incomplete", "pending"
            await asyncio.to_thread(write, "report.md", report_status(report, completion, quality, elapsed))
            await asyncio.to_thread(write, "outcome.json", outcome(completion, quality, elapsed))
    except OSError as error:
        print(f"Ошибка публикации отчёта: {error}", file=sys.stderr)
        if running:
            elapsed = time.time() - manifest["started_at"]
        for target in (store, local) if store is not local else (local,):
            for name, data in (
                ("report.md", report_status(report, "incomplete", "pending", elapsed)),
                ("outcome.json", outcome("incomplete", "pending", elapsed)),
            ):
                try:
                    await asyncio.to_thread(target.write, name, data)
                except OSError as status_error:
                    print(f"Ошибка сохранения статуса: {status_error}", file=sys.stderr)
        return 3
    print(f"{local.path / 'report.md'} ({completion}, {quality})")
    if completion == "incomplete":
        return 3
    return {"pass": 0, "fail": 1, "pending": 4}[quality]
