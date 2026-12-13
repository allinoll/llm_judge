"""Run or resume a judge batch and rebuild its reports from saved data."""

import argparse
import asyncio
import json
import random
import sys
import time
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path

import httpx
from opentelemetry.trace import StatusCode

from judging import holdout
from judging.api import (
    OpenAIAPI,
    openai_cost,
    parse_response,
    record_usage,
    stream_chat,
)
from judging.baseline.judge import BaselineJudge
from judging.common import ROOT, digest
from judging.dataset import load_cases
from judging.report import publish_report, read_reference
from judging.rubric.judge import RubricJudge
from judging.rubric.report import read_diagnostics
from judging.storage import (
    LocalStore,
    S3Store,
    json_bytes,
    keep_lease,
    read_checkpoints,
)
from judging.telemetry import attrs, ids, provider, restore_waiting, step
from judging.token_budget import CHAT_FRAMING_RESERVE, ENCODING, measure_inputs

RETRYABLE_CODES = {408, 429, 500, 502, 503, 504}
PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
RUN_ERROR_CODES = {"OPENAI_CONFIG_ERROR", "INSUFFICIENT_QUOTA", "HTTP_401", "HTTP_402", "HTTP_403", PROVIDER_UNAVAILABLE}
BUDGET = {"request_timeout_s": 30, "start_cutoff_s": 840, "response_cutoff_s": 870, "batch_timeout_s": 900}
MAX_NETWORK_RETRIES = 3
MAX_CONSECUTIVE_503 = 10
# The arbitration text used by manifests written before it was versioned separately.
LEGACY_ARBITRATION_SHA256 = "57b3c29c1fe3707522804a8ed80e9b0936312ffc6d3a221bad265f15a310a8ab"


def config_for(args, judge, source, cases, rules):
    dataset_hash = digest(source)
    gold = {}
    for case in cases:
        if case["id"] not in rules:
            continue
        if args.holdout and judge.mode == "baseline":
            label = {"consensus.winner": case["human_annotations"]["consensus"]["winner"]}
        else:
            label = judge.gold_for(case)
        gold[str(case["id"])] = label
    case_bindings = {str(key): value for key, value in rules.items()}
    options = judge.options()
    manifest = {
        "version": 1,
        "run_id": args.s3.rstrip("/").rsplit("/", 1)[-1] if args.s3 else "/".join(args.out.resolve().parts[-2:]),
        "mode": judge.mode,
        "provider": judge.api.provider,
        "endpoint": judge.api.endpoint,
        "model": judge.api.model,
        "reasoning_effort": options.get("reasoning_effort", options.get("reasoning", {}).get("effort", "N/A")),
        "dataset_sha256": dataset_hash,
        "prompt_version": judge.prompt_version,
        "prompt_sha256": digest(judge.prompt.encode()),
        "system_prompt": judge.prompt,
        "model_options": options,
        "workers": args.workers,
        **BUDGET,
        "case_ids": [case["id"] for case in cases],
        "gold": gold,
        "gold_sha256": digest(gold),
        "diagnostics": args.diagnostics,
    }
    if args.holdout:
        manifest["split"] = "holdout"
        manifest["run_id"] = "holdout/" + manifest["run_id"]
    manifest.update(pricing_usd_per_million=judge.api.reserve_rates,
                    input_token_limit=judge.api.input_token_limit,
                    token_estimator={"encoding": ENCODING, "chat_framing_reserve": CHAT_FRAMING_RESERVE})
    if judge.mode == "rubric" and args.profile != "control":
        manifest["profile"] = args.profile
        manifest["output_retry_effort"] = "none"
    reference_winners = {}
    if judge.mode == "rubric":
        manifest.update(
            rubric_version=judge.bundle["rubric_version"], rubric_sha256=judge.rubric_hash,
            arbitration_prompt=judge.arbitration_prompt,
            arbitration_prompt_sha256=digest(judge.arbitration_prompt.encode()),
            rules_version=judge.bundle["version"], rules_sha256=judge.rules_hash, rule_ids=case_bindings,
            rule_context={key: judge.bundle["rules"][key]["text"] for ids in rules.values() for key in ids},
        )
        manifest["references"] = {}
        for label, path in (("baseline", args.baseline_run), ("accepted", args.reference_run)):
            if path is not None:
                metadata, winners = read_reference(path, manifest, label)
                manifest["references"][label] = metadata
                reference_winners[label] = winners
        if args.diagnostics_run is not None:
            manifest["diagnostic_reference"] = read_diagnostics(args.diagnostics_run, manifest)
    manifest["config_sha256"] = digest(manifest)
    if reference_winners:
        # The reference file hash above already identifies these predictions.
        manifest["reference_winners"] = reference_winners
    return manifest


def retry_after(value):
    if not value:
        return 0
    try:
        return max(0, int(value))
    except ValueError:
        try:
            return max(0, parsedate_to_datetime(value).timestamp() - time.time())
        except (OverflowError, TypeError, ValueError):
            return 0


def read_json(store, name):
    raw = store.read(name)
    return json.loads(raw) if raw is not None else None


class Batch:
    def __init__(self, judge, store, client, manifest, tracer):
        self.tracer = tracer
        start = manifest["started_at"]
        self.judge = judge
        self.store = store
        self.manifest = manifest
        self.client = client
        self.start_cutoff = time.monotonic() + start + manifest["start_cutoff_s"] - time.time()
        self.response_cutoff = self.start_cutoff + manifest["response_cutoff_s"] - manifest["start_cutoff_s"]
        self.slots = asyncio.Semaphore(manifest["workers"])
        self.consecutive_503 = 0
        self.stop = asyncio.Event()
        self.errors = []

    def can_start(self):
        return (not self.stop.is_set() and time.monotonic() < self.start_cutoff
                and (not isinstance(self.store, S3Store) or self.store.owns_run()))

    async def write(self, name, value):
        try:
            await asyncio.to_thread(self.store.write, name, json_bytes(value))
        except OSError:
            self.stop.set()
            raise

    async def tasks(self, operations):
        async def guarded(operation):
            try:
                await operation
            except (OSError, ValueError) as error:
                self.stop.set()
                self.errors.append(error)

        await asyncio.gather(*(guarded(operation) for operation in operations))

    async def post(self, url, payload, started):
        if not self.can_start():
            return None
        started["sent"] = True
        if payload.get("stream"):
            return await stream_chat(self.client, url, payload, started)
        return await self.client.post(url, json=payload)

    async def pause(self, seconds):
        if not self.can_start() or time.monotonic() + seconds >= self.start_cutoff:
            return False
        try:
            await asyncio.wait_for(self.stop.wait(), timeout=seconds)
            return False
        except TimeoutError:
            return self.can_start()

    async def physical(self, name, checkpoint, payload, stage, order, kind, rule_ids):
        async with self.slots:
            if not self.can_start():
                return None
            attempt = {
                "number": len(checkpoint["attempts"]) + 1,
                "state": "in_flight",
                "stage": stage,
                "kind": kind,
                "order": order,
                "model": self.judge.api.model,
                "rule_ids": rule_ids,
            }
            if "reasoning_effort" in payload:
                attempt["reasoning_effort"] = payload["reasoning_effort"]
            previous = [a for a in checkpoint["attempts"] if a["stage"] == stage]
            if previous:
                attempt.update(
                    retry_of=previous[-1]["number"],
                    retry_reason=previous[-1]["error_code"],
                    initial_attempt=previous[0]["number"],
                )
            with step(
                self.tracer,
                "openai.request",
                **{"input.value": payload, "llm.model_name": payload["model"]},
                remaining_before=self.judge.max_attempts - len(checkpoint["attempts"]),
            ) as span:
                attempt["request_span_id"] = ids(span.get_span_context())["span_id"]
                checkpoint["attempts"].append(attempt)
                with step(self.tracer, "attempt.persist", **{"input.value": attempt}) as saved:
                    await self.write(name, checkpoint)
                    saved.set_attribute("output.value", "in_flight")
                started = time.monotonic()
                timeout = min(self.manifest["request_timeout_s"], self.response_cutoff - started)
                try:
                    response = await asyncio.wait_for(
                        self.post(self.judge.api.endpoint, payload, attempt), timeout=timeout
                    )
                except TimeoutError:
                    attempt["timeout"] = True
                    attempt.update(error_code="NETWORK_ERROR", retryable=True)
                except httpx.RequestError:
                    attempt.update(error_code="NETWORK_ERROR", retryable=True)
                else:
                    if response is not None:
                        attempt["http_latency_s"] = time.monotonic() - started
                        self.consume(response, order, rule_ids, attempt)
                if not attempt.pop("sent", False):
                    checkpoint["attempts"].pop()
                    await self.write(name, checkpoint)
                    return None
                attempt.update(state="finished", latency_s=time.monotonic() - started)
                attempt.setdefault("http_latency_s", attempt["latency_s"])
                if attempt.get("http_status") == 503:
                    self.consecutive_503 += 1
                    if self.consecutive_503 == MAX_CONSECUTIVE_503:
                        attempt["error_code"] = PROVIDER_UNAVAILABLE
                else:
                    self.consecutive_503 = 0
                if attempt["error_code"] == PROVIDER_UNAVAILABLE:
                    attempt["retry_not_before"] = time.time() + attempt["retry_after"]
                if attempt["error_code"] in RUN_ERROR_CODES and not self.stop.is_set():
                    self.stop.set()
                    self.errors.append(OSError(f"Кейс {checkpoint['id']}: {attempt['error_code']}"))
                usage = attempt.get("usage", {})
                span.set_attributes(
                    attrs(
                        **attempt,
                        remaining_after=self.judge.max_attempts - len(checkpoint["attempts"]),
                        **{
                            "output.value": attempt.get("raw_verdict", attempt.get("error_code")),
                            "llm.token_count.prompt": usage.get("prompt_tokens"),
                            "llm.token_count.completion": usage.get("completion_tokens"),
                            "reasoning_tokens": usage.get("completion_tokens_details", {}).get("reasoning_tokens"),
                            "cached_tokens": usage.get("prompt_tokens_details", {}).get("cached_tokens"),
                        },
                    )
                )
                if attempt["error_code"]:
                    span.set_status(StatusCode.ERROR)
        with step(self.tracer, "attempt.persist", **{"input.value": attempt["number"]}) as saved:
            await self.write(name, checkpoint)
            saved.set_attribute("output.value", "finished")
        return attempt

    def consume(self, response, order, rule_ids, attempt):
        attempt.update(http_status=response.status_code, retryable=False)
        with step(
            self.tracer, "response.parse", http_status=response.status_code, input_bytes=len(response.content)
        ) as span:
            try:
                body = response.json(parse_constant=reject_json_constant)
            except ValueError:
                body = None
            span.set_attributes(
                attrs(
                    valid_json=isinstance(body, dict),
                    **{"output.value": "object" if isinstance(body, dict) else "invalid"},
                )
            )
        if not response.is_success:
            error = f"HTTP_{response.status_code}"
            provider_error = body.get("error") if isinstance(body, dict) else None
            # Error details may echo sensitive request data. Persist only local codes.
            code = provider_error.get("code") if isinstance(provider_error, dict) else None
            if code == "insufficient_quota":
                error = "INSUFFICIENT_QUOTA"
            elif code == "SERVICE_UNAVAILABLE":
                error = PROVIDER_UNAVAILABLE
            if response.status_code in (400, 404):
                error = "OPENAI_CONFIG_ERROR"
            retry = response.status_code in RETRYABLE_CODES and error != "INSUFFICIENT_QUOTA"
            attempt.update(error_code=error, retryable=retry)
            attempt["retry_after"] = retry_after(response.headers.get("Retry-After"))
            return
        attempt["model_response"] = True
        if not isinstance(body, dict):
            attempt["error_code"] = "PARSING_ERROR"
            return
        record_usage(body, attempt)
        price = openai_cost(attempt.get("usage", {}), self.manifest["pricing_usd_per_million"])
        if price is not None:
            attempt["cost_usd"] = price
        with step(self.tracer, "response.validate", order=order, rule_ids=rule_ids) as span:
            error, verdict = parse_response(self.judge, body, order, rule_ids, attempt)
            attempt.update(error_code=error, verdict=verdict)
            span.set_attributes(
                attrs(
                    valid=error is None,
                    error_code=error,
                    **{"input.value": attempt.get("raw_verdict"), "output.value": verdict or error},
                )
            )

    async def stage(self, name, checkpoint, stage, order, payload, rule_ids):
        attempts = checkpoint["attempts"]
        while True:
            stage_attempts = [attempt for attempt in attempts if attempt["stage"] == stage]
            last = stage_attempts[-1] if stage_attempts else None
            # One shared repair slot per stage. Network retries keep the effective
            # effort of the interrupted attempt, including after a process restart.
            repairs = {a["kind"] for a in stage_attempts} & {"format_retry", "output_retry"}
            if last is None:
                kind = "initial"
            elif last.get("verdict") is not None:
                return last["verdict"]
            else:
                error = last["error_code"]
                retries = sum(attempt["kind"] == "network_retry" for attempt in attempts)
                if last["retryable"] and retries < MAX_NETWORK_RETRIES:
                    kind = "network_retry"
                    if "retry_not_before" not in last:
                        delay = max(last.get("retry_after", 0), 2**retries + random.uniform(0, 0.5))
                        last["retry_not_before"] = time.time() + delay
                        await self.write(name, checkpoint)
                    remaining = max(0, last["retry_not_before"] - time.time())
                    if remaining:
                        with step(
                            self.tracer,
                            "retry.wait",
                            retry_of=last["number"],
                            retry_reason=error,
                            **{"input.value": remaining},
                        ) as span:
                            ready = await self.pause(remaining)
                            span.set_attribute("output.value", ready)
                            if not ready:
                                return None
                elif (
                    not repairs
                    and self.manifest.get("output_retry_effort")
                    and error == "OUTPUT_LIMIT"
                    and last.get("finish_reason") == "length"
                ):
                    kind = "output_retry"
                elif error == "PARSING_ERROR" and not repairs:
                    kind = "format_retry"
                else:
                    return {"status": "eval_error", "error_code": error}
            if len(attempts) >= self.judge.max_attempts:
                return {"status": "eval_error", "error_code": "ATTEMPT_LIMIT"}
            request = payload
            if kind == "output_retry" or "output_retry" in repairs:
                request = {**payload, "reasoning_effort": self.manifest["output_retry_effort"]}
            attempt = await self.physical(name, checkpoint, request, stage, order, kind, rule_ids)
            if attempt is None or attempt["error_code"] == PROVIDER_UNAVAILABLE:
                return None

    async def judge_case(self, case_id, orders, payloads, rule_ids, checkpoint):
        name = f"attempts/{case_id:03d}.json"
        if checkpoint.get("result") is not None:
            return
        keys = (
            "run_id",
            "model",
            "dataset_sha256",
            "prompt_version",
            "prompt_sha256",
            "rules_version",
            "rubric_version",
            "rules_sha256",
            "arbitration_prompt_sha256",
            "reasoning_effort",
        )
        metadata = {k: self.manifest.get(k) for k in keys}
        with step(
            self.tracer,
            "judge.evaluate_pair",
            checkpoint=checkpoint,
            case_id=case_id,
            **metadata,
            **{"input.value": payloads["first"]["messages"][-1]["content"]},
        ) as root:
            with step(self.tracer, "input.validate", **{"input.value": orders}) as span:
                if set(orders) != set(payloads) or not all(p["messages"] for p in payloads.values()):
                    raise ValueError("Неполный контекст пары")
                span.set_attributes({"valid": True, "output.value": "ready"})
            if self.judge.mode == "rubric":
                with step(self.tracer, "rules.load", rule_ids=rule_ids, **{"input.value": rule_ids}) as span:
                    rules = {key: self.manifest["rule_context"][key] for key in rule_ids}
                    span.set_attributes(attrs(**{"output.value": rules}))
            with step(self.tracer, "context.build", **{"input.value": orders}) as span:
                if self.judge.mode == "rubric":
                    for request in payloads.values():
                        excerpts = request["messages"][1]["content"]
                        if any(f"{key}: {value}" not in excerpts for key, value in rules.items()):
                            raise ValueError("Различаются правила запроса и манифеста")
                span.set_attributes(attrs(**{"output.value": {k: digest(v) for k, v in payloads.items()}}))
            with step(
                self.tracer,
                "state.restore",
                attempts_read=len(checkpoint["attempts"]),
                **{"input.value": checkpoint["attempts"]},
            ) as span:
                for attempt in checkpoint["attempts"]:
                    if attempt["state"] == "in_flight":
                        attempt.update(state="unknown", error_code="UNKNOWN_IN_FLIGHT", retryable=True)
                        await self.write(name, checkpoint)
                span.set_attributes(attrs(**{"output.value": [a["state"] for a in checkpoint["attempts"]]}))
            logical = {}
            for stage, order in orders.items():
                with step(
                    self.tracer,
                    "judge." + stage,
                    stage=stage,
                    order=order,
                    **{"input.value": digest(payloads[stage])},
                ) as span:
                    value = await self.stage(name, checkpoint, stage, order, payloads[stage], rule_ids)
                    span.set_attributes(
                        attrs(
                            **{"output.value": value or "interrupted"},
                            remaining=self.judge.max_attempts - len(checkpoint["attempts"]),
                        )
                    )
                if value is None:
                    root.set_attribute("termination", "stopped" if self.stop.is_set() else "cutoff")
                    return
                logical[stage] = value
                if self.judge.mode == "rubric" and stage == "first":
                    continue
                with step(self.tracer, "judge.compare", **{"input.value": logical}) as span:
                    result = self.judge.resolve(logical, orders)
                    span.set_attributes(attrs(**{"output.value": result or "arbitration"}))
                if result is not None:
                    break
            with step(self.tracer, "judge.resolve", **{"input.value": logical}) as span:
                reason = (
                    result.get("reason_code")
                    or result.get("error_code")
                    or ("equal_scores" if stage == "swapped" else stage)
                )
                checkpoint["result"] = result
                span.set_attributes(attrs(reason=reason, **{"output.value": result}))
            with step(self.tracer, "result.persist", **{"input.value": result}) as span:
                await self.write(name, checkpoint)
                span.set_attribute("output.value", name)
            root.set_attributes(
                attrs(
                    termination=result["status"],
                    reason=reason,
                    **{"output.value": result},
                    remaining=self.judge.max_attempts - len(checkpoint["attempts"]),
                )
            )


def ordered_cases(cases, rule_ids, judge, config):
    for index, case in enumerate(case for case in cases if case["id"] in rule_ids):
        case_id = case["id"]
        rules = rule_ids[case_id]
        orders = judge.orders(case_id, index, config["dataset_sha256"], config["diagnostics"])
        yield case_id, orders, {
            stage: judge.payload(case, order, rules, stage) for stage, order in orders.items()
        }, rules


async def run_batch(store, local, judge, api_key, manifest, prepared, phoenix=False):
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    shutdown = asyncio.Event()
    lease = None
    async with httpx.AsyncClient(headers=headers, follow_redirects=False, timeout=None) as client:
        sdk = provider(local.path, phoenix)
        batch = Batch(judge, store, client, manifest, sdk.get_tracer("judging"))
        if isinstance(store, S3Store):
            lease = asyncio.create_task(keep_lease(store, batch.stop, batch.errors, shutdown))
        try:
            final = await asyncio.to_thread(read_json, store, "outcome.json")
            if final and final["completion"] == "complete":
                return await publish_report(store, local, manifest, final=final)
            checkpoints = await asyncio.to_thread(read_checkpoints, store,
                                                  [case_id for case_id, _, _, _ in prepared])
            restore_waiting(local.path, manifest["run_id"], checkpoints)
            missing = any(checkpoint["result"] is None for checkpoint in checkpoints.values())
            if missing and batch.can_start() and not api_key:
                raise ValueError(f"Задайте переменную {judge.api.key_name}")
            if missing and batch.can_start():
                counts = await asyncio.to_thread(read_json, store, "input_tokens.json")
                if counts is None:
                    counts = await asyncio.to_thread(measure_inputs, prepared, judge.api.input_token_limit)
                    await batch.write("input_tokens.json", counts)
            if missing and batch.can_start():
                await batch.tasks(batch.judge_case(case_id, orders, payloads, rules, checkpoints[case_id])
                                  for case_id, orders, payloads, rules in prepared)
            errors = batch.errors
            for error in errors:
                print(f"Ошибка: {error}", file=sys.stderr)
            # Structural and token validation happens before inference.
            if errors and all(isinstance(error, ValueError) for error in errors):
                return 2
            return await publish_report(store, local, manifest, forced_incomplete=bool(errors))
        finally:
            shutdown.set()
            if lease is not None:
                await lease
            await asyncio.to_thread(sdk.shutdown)


def storage_for(path, uri):
    local = LocalStore(path)
    return (S3Store(uri) if uri else local), local


def with_store(path, uri, work):
    store, local = storage_for(path, uri)
    with local.lock():
        if isinstance(store, S3Store):
            store.acquire()
        try:
            return work(store, local)
        finally:
            if isinstance(store, S3Store):
                try:
                    store.release()
                except OSError as error:
                    print(f"Ошибка освобождения прогона: {error}", file=sys.stderr)


def reject_json_constant(value):
    raise ValueError(f"Недопустимая константа JSON: {value}")


def resumed_manifest(saved, config):
    expected = {key: value for key, value in config.items() if key != "reference_winners"}
    if saved.get("run_id") == expected["run_id"].split("/")[-1] and "/" in expected["run_id"]:
        expected["run_id"] = saved["run_id"]
        del expected["config_sha256"]
        expected["config_sha256"] = digest(expected)
    if (expected.get("arbitration_prompt_sha256") == LEGACY_ARBITRATION_SHA256
            and "arbitration_prompt_sha256" not in saved and "arbitration_prompt" not in saved):
        for key in ("arbitration_prompt", "arbitration_prompt_sha256", "config_sha256"):
            del expected[key]
        expected["config_sha256"] = digest(expected)
    if any(saved.get(key) != value for key, value in expected.items()):
        raise ValueError("Для --resume нужен сохранённый прогон с той же конфигурацией")
    if "reference_winners" in config:
        return {**saved, "reference_winners": config["reference_winners"]}
    return saved


def run(args):
    started_at = time.time()
    mode = args.judge
    if args.diagnostics and mode != "rubric":
        raise ValueError("--diagnostics доступен в режиме rubric")
    if args.diagnostics and any((args.baseline_run, args.reference_run, args.diagnostics_run)):
        raise ValueError("Ориентиры задаются для основного прогона, а не для --diagnostics")
    if args.holdout:
        if (args.diagnostics or args.diagnostics_run or args.limit != 150 or args.profile != "control"
                or args.dataset != ROOT / "eval.jsonl" or args.rules != ROOT / "rules/ozon-ru-v0.3.json"):
            raise ValueError("Holdout запускается целиком на control 0.3, без подмены входов или диагностики")
        ids = holdout.IDS
    else:
        ids = (151, 152) if args.diagnostics else range(1, args.limit + 1)
    if mode != "rubric" and any((args.baseline_run, args.reference_run, args.diagnostics_run)):
        raise ValueError("Ориентиры доступны в режиме rubric")
    try:
        source = holdout.frozen_source(holdout.FOLDER) if args.holdout else args.dataset.read_bytes()
        cases = load_cases(source, ids, rubric=mode == "rubric")
        api = OpenAIAPI()
        api.streaming = args.stream
        if mode == "rubric":
            judge = RubricJudge(api, args.rules, dataset_hash=digest(source),
                                calibrated=args.profile == "calibrated")
        else:
            judge = BaselineJudge(api)
        rules = {case["id"]: judge.rules_for(case) for case in cases if case["type"] != "вне_домена"}
        if args.diagnostics and len(rules) != 2:
            raise ValueError("Диагностические кейсы №151–152 должны быть доменными")
        if mode == "rubric" and len(cases) == 150 and len(rules) != 135:
            raise ValueError("Контрольный набор должен содержать 135 доменных пар и 15 пропусков")
        config = config_for(args, judge, source, cases, rules)
    except FileNotFoundError as error:
        raise ValueError(f"Не найден файл входа или конфигурации: {error.filename}") from error
    prepared = list(ordered_cases(cases, rules, judge, config))
    api_key = judge.api.read_key()
    def execute(store, local):
        existing = read_json(store, "manifest.json")
        if existing is not None:
            if not (args.resume or args.resume_if_exists):
                raise ValueError("Место уже содержит прогон. Укажите --resume или новый --out/--s3")
            manifest = resumed_manifest(existing, config)
            if manifest != existing:
                store.write("manifest.json", json_bytes(manifest))
        else:
            if args.resume:
                raise ValueError("Для --resume нужен сохранённый прогон с той же конфигурацией")
            if any(item.name != ".lock" for item in local.path.iterdir()):
                raise ValueError("Место уже содержит прогон. Укажите --resume или новый --out/--s3")
            if prepared and not api_key:
                raise ValueError(f"Задайте переменную {judge.api.key_name}")
            manifest = {**config, "sampling": api.sampling, "started_at": started_at,
                        "started_at_utc": datetime.fromtimestamp(started_at, UTC).isoformat()}
            store.write("manifest.json", json_bytes(manifest))
            if store is not local:
                local.write("manifest.json", json_bytes(manifest))
        return asyncio.run(run_batch(store, local, judge, api_key, manifest, prepared, args.phoenix))

    return with_store(args.out, args.s3, execute)


def report(args):
    def execute(store, local):
        manifest = read_json(store, "manifest.json")
        if manifest is None:
            raise ValueError("В прогоне нет manifest.json")
        if manifest.get("model") != OpenAIAPI.model or manifest.get("mode") not in {"baseline", "rubric"}:
            raise ValueError("Неизвестная модель или режим сохранённого прогона")
        final = read_json(store, "outcome.json")
        review = json.loads(args.review.read_bytes()) if args.review else None
        async def regenerate():
            shutdown = asyncio.Event()
            lease = (asyncio.create_task(keep_lease(store, asyncio.Event(), [], shutdown))
                     if isinstance(store, S3Store) else None)
            try:
                return await publish_report(store, local, manifest, final=final, review=review,
                                            forced_incomplete=manifest.get("version") == 1 and final is None)
            finally:
                shutdown.set()
                if lease is not None:
                    await lease

        return asyncio.run(regenerate())

    return with_store(args.run, args.s3, execute)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    launch = commands.add_parser("run", help="запустить или возобновить прогон")
    launch.add_argument("--judge", choices=("baseline", "rubric"), default="baseline",
                        type=lambda mode: "rubric" if mode == "luna" else mode)
    launch.add_argument("--phoenix", action="store_true")
    launch.add_argument("--stream", action="store_true")
    launch.add_argument("--model", choices=("luna",), default="luna")
    launch.add_argument("--provider", choices=("openai",), default="openai")
    launch.add_argument("--profile", choices=("control", "retry", "calibrated"), default="control",
                        help="Профиль полного судьи OpenAI. control воспроизводит настройки КТ-3")
    launch.add_argument("--holdout", action="store_true", help="отдельная замороженная выборка №153–182")
    launch.add_argument("--dataset", type=Path, default=ROOT / "eval.jsonl")
    launch.add_argument("--rules", type=Path, default=ROOT / "rules/ozon-ru-v0.3.json")
    launch.add_argument("--out", type=Path, required=True)
    launch.add_argument("--limit", type=int, choices=range(1, 151), metavar="1..150", default=150)
    launch.add_argument("--workers", type=int, choices=range(1, 11), metavar="1..10", default=10)
    resume = launch.add_mutually_exclusive_group()
    resume.add_argument("--resume", action="store_true", help="продолжить сохранённый прогон")
    resume.add_argument("--resume-if-exists", action="store_true", help="продолжить сохранённый или начать новый")
    launch.add_argument("--diagnostics", action="store_true")
    launch.add_argument("--baseline-run", type=Path)
    launch.add_argument("--reference-run", type=Path)
    launch.add_argument("--diagnostics-run", type=Path)
    replay = commands.add_parser("replay", help="воспроизвести пару офлайн")
    replay.add_argument("--run", type=Path, required=True)
    replay.add_argument("--case-id", type=int, required=True)
    offline = commands.add_parser("report", help="пересчитать отчёт без запросов к модели")
    offline.add_argument("--run", type=Path, required=True)
    offline.add_argument("--review", type=Path)
    for command in (launch, offline):
        command.add_argument("--s3", help="S3-каталог прогона вида s3://bucket/prefix/run_id")
    args = parser.parse_args()
    try:
        if args.command == "replay":
            from judging.replay import replay_case
            record = replay_case(args.run, args.case_id)
            print(json.dumps(record, ensure_ascii=False, indent=2))
            return 0 if record["matches"] else 1
        return run(args) if args.command == "run" else report(args)
    except (ImportError, ValueError, TypeError, KeyError) as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 2
    except OSError as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
