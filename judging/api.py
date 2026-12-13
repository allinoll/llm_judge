"""OpenAI Chat Completions requests, responses, and billed usage."""

import os
from typing import ClassVar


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

    def read_key(self):
        key = os.environ.get(self.key_name, "").strip()
        if key and (not key.isascii() or not key.isprintable() or " " in key):
            raise ValueError("OPENAI_API_KEY содержит недопустимые символы")
        return key

    def options(self):
        return {"reasoning_effort": "low", self.output_field: self.output_token_limit, "store": False}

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
    return ((prompt - cached - written) * rates["input"] + cached * rates["cached"]
            + written * rates["cache_write"] + output * rates["output"]) / 1_000_000


def chat_text(payload, attempt):
    try:
        choice = payload["choices"][0]
        message = choice["message"]
        finish = choice["finish_reason"]
        content = message.get("content")
    except (AttributeError, IndexError, KeyError, TypeError):
        return "PARSING_ERROR", None
    attempt["finish_reason"] = finish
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
        attempt["usage"] = usage
    attempt["response_model"] = payload.get("model")
    attempt["response_provider"] = payload.get("provider")
    attempt["system_fingerprint"] = payload.get("system_fingerprint")
    attempt["response_id"] = payload.get("id")
