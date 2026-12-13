"""Estimate chat prompts locally and retain the estimate with the run."""

import json
from functools import lru_cache

PAIR_INPUT_LIMIT = 1000
ENCODING = "o200k_base"
CHAT_FRAMING_RESERVE = 64


@lru_cache(maxsize=1)
def encoding():
    import tiktoken

    return tiktoken.get_encoding(ENCODING)


def measure_inputs(prepared, input_token_limit):
    count_text = encoding().encode_ordinary

    @lru_cache(maxsize=1024)
    def count(value):
        return len(count_text(value))

    counts = {}
    for case_id, _, payloads, _ in prepared:
        stages = {}
        for stage, payload in payloads.items():
            messages = payload["messages"]
            pair = count(messages[-1]["content"])
            schema = ""
            if "response_format" in payload:
                schema = json.dumps(payload["response_format"], ensure_ascii=False, separators=(",", ":"))
            full = sum(count(item["content"]) for item in messages) + count(schema) + CHAT_FRAMING_RESERVE
            if pair > PAIR_INPUT_LIMIT:
                raise ValueError(f"Кейс {case_id} ({stage}): оценка входа пары {pair} токенов, лимит {PAIR_INPUT_LIMIT}")
            if full > input_token_limit:
                raise ValueError(f"Кейс {case_id} ({stage}): оценка полного входа {full} токенов, лимит {input_token_limit}")
            stages[stage] = {"pair": pair, "full": full}
        counts[str(case_id)] = stages
    return counts
