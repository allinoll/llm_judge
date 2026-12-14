"""Shared retry policy for live requests and offline replay."""

MAX_NETWORK_RETRIES = 3


def next_kind(history, network_retries, output_retry_effort):
    """History belongs to one stage. Network retries are counted across the pair."""
    if not history:
        return "initial"
    last = history[-1]
    if last.get("verdict") is not None:
        return None
    if last["retryable"] and network_retries < MAX_NETWORK_RETRIES:
        return "network_retry"
    if any(a["kind"] in ("format_retry", "output_retry") for a in history):
        return None
    if last["error_code"] == "PARSING_ERROR":
        return "format_retry"
    if (output_retry_effort and last["error_code"] == "OUTPUT_LIMIT"
            and last.get("finish_reason") == "length"):
        return "output_retry"
    return None


def attempt_payload(payload, history, kind, output_retry_effort):
    """Network retries keep the effective effort of the interrupted request."""
    if kind == "output_retry" or any(a["kind"] == "output_retry" for a in history):
        return {**payload, "reasoning_effort": output_retry_effort}
    return payload
