"""Token counter: what every Gemini call used (input, audio input, output) and what it cost.

The Gemini services (app/services/stt.py, scoring.py) call note() with each raw response.
Code that runs an operation wraps it in collect() and then saves the collected calls
(budget.record_tokens). Outside collect() note() does nothing, so scripts and tests are unaffected.

Prices come from AI_PRICES in .env, in US dollars per 1 million tokens:
    AI_PRICES=gemini-3.1-pro-preview=2.00/12.00, gemini-3.8-flash=0.50/3.00/1.00
    model=input/output[/audio input]   (audio input falls back to the input price)
A model without a price still gets its tokens counted; its cost is unknown (None).
Output tokens include «thinking» tokens: Google bills them as output.
"""

import os
from contextlib import contextmanager
from contextvars import ContextVar

_calls: ContextVar[list | None] = ContextVar("gemini_calls", default=None)


@contextmanager
def collect():
    """Collect the Gemini calls made inside the block (works across awaits)."""
    calls: list[dict] = []
    token = _calls.set(calls)
    try:
        yield calls
    finally:
        _calls.reset(token)


def note(model: str, data: dict | None) -> None:
    """Record one Gemini response. Never raises: counting must not break scoring."""
    calls = _calls.get()
    if calls is None or not isinstance(data, dict):
        return
    try:
        tokens = extract(data)
    except (TypeError, ValueError, AttributeError):
        return
    if tokens:
        calls.append({"model": str(model)[:60], **tokens})


def extract(data: dict) -> dict | None:
    """Input / audio input / output tokens from either response format used in the project."""
    usage = data.get("usage") or {}
    if "total_input_tokens" in usage:  # Interactions API (speech recognition, listening pass)
        audio = sum(int(m.get("tokens") or 0) for m in usage.get("input_tokens_by_modality") or []
                    if str(m.get("modality", "")).lower() == "audio")
        total_in = int(usage.get("total_input_tokens") or 0)
        output = int(usage.get("total_output_tokens") or 0) + int(usage.get("total_thought_tokens") or 0)
        return {"input_tokens": total_in - audio, "audio_tokens": audio, "output_tokens": output}
    if "prompt_tokens" in usage:  # OpenAI-compatible endpoint (scoring); completion includes reasoning
        return {"input_tokens": int(usage.get("prompt_tokens") or 0), "audio_tokens": 0,
                "output_tokens": int(usage.get("completion_tokens") or 0)}
    meta = data.get("usageMetadata") or {}
    if meta:  # native generateContent format, in case a service switches to it
        audio = sum(int(m.get("tokenCount") or 0) for m in meta.get("promptTokensDetails") or []
                    if str(m.get("modality", "")).upper() == "AUDIO")
        total_in = int(meta.get("promptTokenCount") or 0)
        output = int(meta.get("candidatesTokenCount") or 0) + int(meta.get("thoughtsTokenCount") or 0)
        return {"input_tokens": total_in - audio, "audio_tokens": audio, "output_tokens": output}
    return None


def prices() -> dict[str, tuple[float, float, float]]:
    """{model: (input, output, audio input)} in $ per 1M tokens, from AI_PRICES."""
    result = {}
    for item in os.getenv("AI_PRICES", "").split(","):
        if "=" not in item:
            continue
        model, _, values = item.partition("=")
        try:
            numbers = [float(v) for v in values.strip().split("/")]
        except ValueError:
            continue
        if len(numbers) >= 2:
            result[model.strip()] = (numbers[0], numbers[1], numbers[2] if len(numbers) > 2 else numbers[0])
    return result


def cost(call: dict, table: dict | None = None) -> float | None:
    """Dollars for one call, or None if the model has no price in AI_PRICES."""
    price = (table if table is not None else prices()).get(call["model"])
    if price is None:
        return None
    text_in, out, audio_in = price
    return (call["input_tokens"] * text_in + call["audio_tokens"] * audio_in
            + call["output_tokens"] * out) / 1_000_000
