"""Recompute a case from the durable attempt log, without a client or credentials."""

import json

from opentelemetry.trace import NoOpTracer

from judging import holdout
from judging.api import OpenAIAPI, parse_response
from judging.baseline.judge import BaselineJudge
from judging.common import ROOT, digest
from judging.dataset import load_cases
from judging.rubric.judge import RubricJudge
from judging.storage import LocalStore, read_checkpoints
from judging.telemetry import attrs, provider, step


def trace_id(manifest, checkpoint):
    return (
        checkpoint.get("trace_id")
        or digest([manifest["config_sha256"], manifest["started_at"], checkpoint["id"]])[:32]
    )


def replay_case(folder, case_id, tracer=None):
    tracer = tracer or NoOpTracer()
    manifest = json.loads((folder / "manifest.json").read_bytes())
    source = (
        holdout.frozen_source(holdout.FOLDER)
        if manifest.get("split") == "holdout"
        else (ROOT / "eval.jsonl").read_bytes()
    )
    if digest(source) != manifest["dataset_sha256"]:
        raise ValueError("Изменился набор")
    rubric = manifest["mode"] == "rubric"
    cases = load_cases(source, manifest["case_ids"], rubric=rubric)
    domain = {c["id"]: c for c in cases if c["type"] != "вне_домена"}
    if case_id not in domain:
        raise ValueError("В журнале нет такой доменной пары")
    checkpoint = read_checkpoints(LocalStore(folder), domain)[case_id]
    if not checkpoint["result"]:
        raise ValueError("Незавершённая пара")
    api = OpenAIAPI()
    api.streaming = manifest["model_options"].get("stream", False)
    judge = BaselineJudge(api)
    if rubric:
        path = next(
            (p for p in (ROOT / "rules").glob("*.json") if digest(p.read_bytes()) == manifest["rules_sha256"]),
            None,
        )
        if path is None:
            raise ValueError("Нет нужной версии правил")
        judge = RubricJudge(api, path, digest(source), calibrated=manifest["prompt_version"] == "rubric-v2")
        if manifest.get("arbitration_prompt", judge.arbitration_prompt) != judge.arbitration_prompt:
            raise ValueError("Изменился промпт арбитра")
    if judge.prompt != manifest["system_prompt"] or judge.options() != manifest["model_options"]:
        raise ValueError("Изменился протокол")
    case = domain[case_id]
    rules = judge.rules_for(case)
    orders = judge.orders(case_id, list(domain).index(case_id), digest(source), manifest["diagnostics"])
    logical, events, index = {}, [], 0
    attempts = checkpoint["attempts"]
    result = None
    for stage, order in orders.items():
        value = None
        while index < len(attempts) and attempts[index]["stage"] == stage:
            a = attempts[index]
            index += 1
            if a["number"] != index or a["order"] != list(order) or a["rule_ids"] != rules:
                raise ValueError("Расхождение порядка, номера попытки или правил")
            with tracer.start_as_current_span(
                "replay." + stage,
                record_exception=False,
                set_status_on_exception=False,
                attributes=attrs(
                    run_id=manifest["run_id"],
                    case_id=case_id,
                    reconstructed=True,
                    **{
                        "input.value": judge.payload(case, order, rules, stage),
                        "openinference.span.kind": "CHAIN",
                        "recorded_attempt": a,
                    },
                ),
            ) as span:
                if a.get("model_response", a.get("http_status") == 200):
                    message = {"content": a.get("raw_verdict"), "refusal": a.get("refusal")}
                    choice = {"message": message, "finish_reason": a.get("finish_reason")}
                    error, verdict = parse_response(
                        judge, {"choices": [choice]}, order, rules, {"usage": a.get("usage", {})}
                    )
                else:
                    error, verdict = a["error_code"], None
                value = verdict or {"status": "eval_error", "error_code": error}
                events.append({**a, "verdict": verdict, "error_code": error})
                span.set_attributes(attrs(**{"output.value": value}))
        if value is None:
            if index < judge.max_attempts:
                raise ValueError("Отсутствует этап " + stage)
            value = {"status": "eval_error", "error_code": "ATTEMPT_LIMIT"}
        logical[stage] = value
        result = judge.resolve(logical, orders)
        if result is not None:
            break
    if index != len(attempts) or result is None:
        raise ValueError("Нарушена последовательность этапов")
    return {
        "trace_id": trace_id(manifest, checkpoint),
        "reconstructed": "trace_id" not in checkpoint,
        "run_id": manifest["run_id"],
        "directory": folder.parent.name,
        "case_id": case_id,
        **{
            k: manifest[k]
            for k in (
                "dataset_sha256",
                "prompt_version",
                "prompt_sha256",
                "rules_version",
                "rubric_version",
                "arbitration_prompt_sha256",
            )
            if k in manifest
        },
        "input": {k: case[k] for k in ("query", "answer_a", "answer_b")},
        "rules": {k: manifest["rule_context"][k] for k in rules},
        "attempts": events,
        "result": result,
        "matches": result == checkpoint["result"],
        "consensus": manifest["gold"][str(case_id)],
    }


def demo():
    """Export a timed offline replay to local Phoenix, never backdate historical spans."""
    from pathlib import Path
    from tempfile import TemporaryDirectory

    with TemporaryDirectory() as tmp:
        sdk = provider(Path(tmp), True)
        tracer = sdk.get_tracer("judging.replay")
        try:
            for saved in sorted((ROOT / "runs/reconstructed").glob("*.json")):
                record = json.loads(saved.read_bytes())
                folder = ROOT / "runs" / record["directory"] / record["run_id"]
                with step(
                    tracer,
                    "replay.evaluate_pair",
                    checkpoint={},
                    run_id=record["run_id"],
                    case_id=record["case_id"],
                    reconstructed=True,
                    source_trace_id=record["trace_id"],
                    **{"input.value": record["input"]},
                ) as root:
                    result = replay_case(folder, record["case_id"], tracer)
                    if result != record:
                        raise ValueError("Архив не совпадает с реплеем")
                    root.set_attributes(attrs(**{"output.value": result["result"]}))
                    print(saved.name, f"{root.get_span_context().trace_id:032x}")
        finally:
            sdk.shutdown()
        if "export.error" in (Path(tmp) / "spans.jsonl").read_text():
            raise SystemExit(1)


if __name__ == "__main__":
    demo()
