"""OpenTelemetry instrumentation. The local span journal also serves as JSON logs."""

import argparse
import gzip
import json
import os
import re
import sys
import threading
from contextlib import contextmanager
from itertools import batched
from pathlib import Path

import requests
from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)
from opentelemetry.sdk.trace.sampling import ALWAYS_ON

RESOURCE = Resource({"service.name": "llm-judge", "openinference.project.name": "llm-judge"})
ENDPOINT = "http://127.0.0.1:6006/v1/traces"
SENSITIVE = re.compile(
    r"(?i)\b(?:authorization|(?:set-)?cookie|bearer|[\w-]*(?:api[_-]?key|secret|password|access_token))\b|\bsk-[\w-]{8,}"
)


def clean(text):
    if not isinstance(text, str):
        return text
    key = os.getenv("OPENAI_API_KEY", "").strip()
    if SENSITIVE.search(text) or (key and key in text):
        return "[REDACTED]"
    return text


def attrs(**values):
    return {
        k: clean(json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list, tuple)) else v)
        for k, v in values.items()
        if v is not None
    }


def ids(context):
    return {"trace_id": f"{context.trace_id:032x}", "span_id": f"{context.span_id:016x}"}


class Journal(SpanExporter):
    def __init__(self, path):
        self.path = path / "spans.jsonl"
        self.lock = threading.Lock()

    def write(self, row):
        try:
            with self.lock, self.path.open("a", encoding="utf-8") as file:
                file.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError:
            print("LOCAL_TELEMETRY_WRITE_FAILED", file=sys.stderr)

    def export(self, spans):
        for span in spans:
            self.write(
                {
                    **ids(span.context),
                    "parent_span_id": ids(span.parent)["span_id"] if span.parent else None,
                    "name": span.name,
                    "start_ns": span.start_time,
                    "end_ns": span.end_time,
                    "duration_s": (span.end_time - span.start_time) / 1e9,
                    "status": span.status.status_code.name,
                    **span.attributes,
                }
            )
        return SpanExportResult.SUCCESS


class Phoenix(SpanExporter):
    """Fixed loopback destination. No environment headers, proxies, redirects or HTTP retries."""

    def __init__(self, journal):
        self.journal = journal

    def export(self, spans):
        try:
            with requests.Session() as session:
                session.trust_env = False
                reply = session.post(
                    ENDPOINT,
                    data=encode_spans(spans).SerializeToString(),
                    headers={"Content-Type": "application/x-protobuf"},
                    timeout=2,
                    allow_redirects=False,
                )
                if reply.status_code == 200:
                    return SpanExportResult.SUCCESS
        except (requests.RequestException, ValueError, TypeError, OSError):
            return self.failure(spans)
        return self.failure(spans)

    def failure(self, spans):
        print(f"PHOENIX_EXPORT_FAILED ({len(spans)})", file=sys.stderr)
        if self.journal is None:
            return SpanExportResult.FAILURE
        for span in spans:
            self.journal.write(
                {
                    **ids(span.context),
                    "name": "export.error",
                    "error_code": "PHOENIX_EXPORT_FAILED",
                    "run_id": span.attributes["run_id"],
                    "case_id": span.attributes["case_id"],
                }
            )
        return SpanExportResult.FAILURE


def provider(path, phoenix):
    sdk = TracerProvider(
        resource=RESOURCE,
        sampler=ALWAYS_ON,
        shutdown_on_exit=False,
    )
    journal = Journal(path)
    sdk.add_span_processor(SimpleSpanProcessor(journal))
    if phoenix:
        sdk.add_span_processor(BatchSpanProcessor(Phoenix(journal), max_queue_size=16384))
    return sdk


@contextmanager
def step(tracer, name, *, checkpoint=None, **fields):
    parent = trace.get_current_span()
    context = None
    if checkpoint is not None:
        context = Context()
        if "trace_id" in checkpoint:
            previous = trace.SpanContext(
                int(checkpoint["trace_id"], 16), int(checkpoint["span_id"], 16), True, trace.TraceFlags(1)
            )
            context = trace.set_span_in_context(trace.NonRecordingSpan(previous), context)
            name = "judge.resume"
    else:
        fields.update(
            {
                k: parent.attributes[k]
                for k in (
                    "case_id",
                    "run_id",
                    "model",
                    "dataset_sha256",
                    "prompt_version",
                    "prompt_sha256",
                    "rules_version",
                    "rubric_version",
                    "stage",
                )
                if k in parent.attributes
            }
        )
    fields["openinference.span.kind"] = "LLM" if name == "openai.request" else "CHAIN"
    with tracer.start_as_current_span(
        name, context=context, attributes=attrs(**fields), record_exception=False, set_status_on_exception=False
    ) as span:
        if checkpoint is not None and "trace_id" not in checkpoint:
            checkpoint.update(ids(span.get_span_context()))
        try:
            yield span
        except BaseException as exc:
            span.set_status(trace.StatusCode.ERROR)
            span.set_attribute("exception.type", type(exc).__name__)
            raise


def journal_lines(folder):
    plain = folder / "spans.jsonl"
    archive = folder / "spans.jsonl.gz"
    if plain.exists():
        with plain.open("rb") as stream:
            yield from stream
    elif archive.exists():
        with gzip.open(archive, "rb") as stream:
            yield from stream


def restore_waiting(folder, run_id, checkpoints):
    """Reuse a stopped root even if no HTTP slot was acquired before shutdown."""
    if not (folder / "spans.jsonl").exists():
        return
    try:
        for line in journal_lines(folder):
            try:
                row = json.loads(line)
                if (
                    row["run_id"] != run_id
                    or row["name"] != "judge.evaluate_pair"
                    or row.get("termination") not in ("stopped", "cutoff")
                ):
                    continue
                cp = checkpoints.get(row["case_id"])
                if (
                    cp
                    and not cp["attempts"]
                    and "trace_id" not in cp
                    and 0 < int(row["trace_id"], 16) < 2**128
                    and 0 < int(row["span_id"], 16) < 2**64
                ):
                    cp.update(trace_id=row["trace_id"], span_id=row["span_id"])
            except (ValueError, TypeError, KeyError):
                continue
    except OSError:
        print("LOCAL_TELEMETRY_READ_FAILED", file=sys.stderr)


def saved_spans(folder, case_id=None):
    """Restore SDK records without creating new IDs or timing the archive as a new run."""
    for line in journal_lines(folder):
        row = json.loads(line)
        if row["name"] == "export.error" or (case_id is not None and row["case_id"] != case_id):
            continue
        tid = int(row.pop("trace_id"), 16)
        parent = row.pop("parent_span_id")
        row.pop("duration_s")
        yield ReadableSpan(
            name=row.pop("name"),
            context=trace.SpanContext(tid, int(row.pop("span_id"), 16), False, trace.TraceFlags(1)),
            parent=trace.SpanContext(tid, int(parent, 16), False, trace.TraceFlags(1)) if parent else None,
            resource=RESOURCE,
            start_time=row.pop("start_ns"),
            end_time=row.pop("end_ns"),
            status=trace.Status(trace.StatusCode[row.pop("status")]),
            attributes=attrs(**row),
        )


def restore():
    parser = argparse.ArgumentParser(description="Загрузить сохранённые спаны КТ-4 в локальный Phoenix")
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--case-id", type=int)
    args = parser.parse_args()
    traces = set()
    exporter = Phoenix(None)
    for batch in batched(saved_spans(args.run, args.case_id), 128):
        if exporter.export(batch) != SpanExportResult.SUCCESS:
            raise SystemExit(1)
        traces.update(ids(s.context)["trace_id"] for s in batch)
    if not traces:
        parser.error("В этом журнале нет подходящих спанов КТ-4")
    print("Трейсов:", len(traces))
    if args.case_id:
        print(*sorted(traces))


if __name__ == "__main__":
    restore()
