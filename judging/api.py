"""OpenAI Chat Completions requests, responses, and billed usage."""

import json
import os
import time
from typing import ClassVar

import httpx

from judging.telemetry import clean


class OpenAIAPI:
    provider = "openai"
    endpoint = "https://api.openai.com/v1/chat/completions"
    key_name = "OPENAI_API_KEY"
    model = "gpt-6-luna"
    sampling: ClassVar[dict] = {"temperature": None, "seed": None}
    input_token_limit = 3000
    output_token_limit = 800
    output_field = "max_completion_tokens"
    reserve_rates: ClassVar[dict] = {"input": 0.10, "cached": 0.01, "cache_write": 0.125, "output": 0.50}

    streaming = False

    def read_key(self):
        key = os.environ.get(self.key_name, "").strip()
        if key and (not key.isascii() or not key.isprintable() or " " in key):
            raise ValueError("OPENAI_API_KEY содержит недопустимые символы")
        return key

    def options(self):
        stream = {"stream": True, "stream_options": {"include_usage": True}} if self.streaming else {}
        return {**stream, "reasoning_effort": "low", self.output_field: self.output_token_limit, "store": False}

    def payload(self, options, messages):
        return {"model": self.model, **options, "messages": messages}

    def extract(self, payload, attempt):
        return chat_text(payload, attempt)


def openai_cost(usage, rates):
    """Cache reads and writes are disjoint subsets of prompt_tokens."""
    details = usage.get("prompt_tokens_details") or {}
    if not isinstance(details, dict):
        return None
    prompt, output = usage.get("prompt_tokens"), usage.get("completion_tokens")
    cached, written = details.get("cached_tokens", 0), details.get("cache_write_tokens", 0)
    if any(type(n) is not int or n < 0 for n in (prompt, output, cached, written)):
        return None
    if cached + written > prompt:
        return None
    return (
        (prompt - cached - written) * rates["input"]
        + cached * rates["cached"]
        + written * rates["cache_write"]
        + output * rates["output"]
    ) / 1_000_000


def chat_text(payload, attempt):
    try:
        choice = payload["choices"][0]
        message = choice["message"]
        finish = choice["finish_reason"]
        content = message.get("content")
    except (AttributeError, IndexError, KeyError, TypeError):
        return "PARSING_ERROR", None
    attempt["finish_reason"] = finish if finish in ("stop", "length", "content_filter") else "unknown"
    content = clean(content)
    if message.get("refusal"):
        attempt["refusal"] = True
    if isinstance(content, str):
        attempt["raw_verdict"] = content
    if finish == "content_filter" or message.get("refusal"):
        return "MODEL_REFUSAL", None
    if finish == "length":
        return "OUTPUT_LIMIT", None
    if finish != "stop" or not isinstance(content, str):
        return "PARSING_ERROR", None
    return None, content


def record_usage(payload, attempt):
    usage = payload.get("usage")
    if isinstance(usage, dict):
        filtered = {
            k: usage[k]
            for k in ("prompt_tokens", "completion_tokens", "total_tokens")
            if type(usage.get(k)) is int
        }
        for key, names in (
            ("prompt_tokens_details", ("cached_tokens", "cache_write_tokens")),
            ("completion_tokens_details", ("reasoning_tokens",)),
        ):
            details = usage.get(key)
            if isinstance(details, dict):
                if any(type(details[k]) is not int for k in names if k in details):
                    return
                filtered[key] = {k: details[k] for k in names if k in details}
            elif details is not None:
                return
        attempt["usage"] = filtered
    for key, name in (
        ("model", "response_model"),
        ("provider", "response_provider"),
        ("system_fingerprint", "system_fingerprint"),
        ("id", "response_id"),
    ):
        if isinstance(payload.get(key), str):
            attempt[name] = clean(payload[key])


async def stream_chat(client, url, payload, attempt):
    """Assemble one Chat Completion from SSE. The clock stops at first visible content."""
    started = time.monotonic()
    async with client.stream("POST", url, json=payload) as response:
        if not response.is_success:
            await response.aread()
            return response
        text, meta, finish, refusal = [], {}, None, False
        async for line in response.aiter_lines():
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                if finish is None:
                    break
                message = {"content": "".join(text), "refusal": refusal}
                return httpx.Response(
                    200, json={**meta, "choices": [{"message": message, "finish_reason": finish}]}
                )
            try:
                chunk = json.loads(data)
                if "error" in chunk:
                    break
                for field in ("model", "usage", "id", "system_fingerprint"):
                    if chunk.get(field) is not None:
                        meta[field] = chunk[field]
                for choice in chunk["choices"]:
                    delta = choice["delta"]
                    if delta.get("content"):
                        if not isinstance(delta["content"], str):
                            raise ValueError
                        attempt.setdefault("ttft_s", time.monotonic() - started)
                        text.append(delta["content"])
                    refusal |= bool(delta.get("refusal"))
                    finish = choice.get("finish_reason") or finish
            except (TypeError, KeyError, ValueError, AttributeError):
                return httpx.Response(200, json={})
        raise httpx.ReadError("Incomplete SSE")


def parse_response(judge, body, order, rule_ids, attempt):
    error, verdict = judge.parse(body, order, rule_ids, attempt)
    if error != "MODEL_REFUSAL":
        usage = attempt.get("usage", {})
        for key, limit, code in (
            ("prompt_tokens", judge.api.input_token_limit, "INPUT_LIMIT"),
            ("completion_tokens", judge.api.output_token_limit, "OUTPUT_LIMIT"),
        ):
            if type(usage.get(key)) is int and usage[key] > limit:
                return code, None
    return error, verdict
