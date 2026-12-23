"""Beijing DashScope text Chat Completions only, no tools/cache writes/thinking.

See https://help.aliyun.com/zh/model-studio/qwen3-8-flash . Reserve the entire
published context as input (including any provider framing), not a token guess.
"""
from decimal import Decimal
from typing import Any

from resumematch.core.config import Settings

MODEL = "qwen3.8-flash"
ENDPOINT = "https://dashscope.aliyuncs.com/compatible-mode/v1"
CONTEXT_CEILING = 1_000_000
INPUT_RATE = Decimal("0.8")
OUTPUT_RATE = Decimal("2.7")


def supported(settings: Settings) -> bool:
    return (
        settings.llm_fallback_provider == "qwen"
        and settings.llm_fallback_model == MODEL
        and (settings.llm_fallback_base_url or "").rstrip("/") == ENDPOINT
        and valid_tariff(settings.fallback_currency, settings.fallback_input_price_per_million,
                         settings.fallback_output_price_per_million)
    )


def valid_tariff(currency: str | None, input_rate: Decimal | None, output_rate: Decimal | None) -> bool:
    return currency == "CNY" and input_rate == INPUT_RATE and output_rate == OUTPUT_RATE


def input_ceiling(settings: Settings, provider: str, model: str, payload: dict[str, Any]) -> int:
    if not supported(settings) or provider != "qwen" or model != MODEL:
        raise ValueError("No approved fallback tariff for this endpoint and model")
    if set(payload) != {"model", "messages", "response_format", "temperature",
                        "max_tokens", "stream", "enable_thinking"} or (
        payload["model"] != model or payload["enable_thinking"] is not False
        or payload["stream"] is not False or payload["response_format"] != {"type": "json_object"}
        or type(payload["max_tokens"]) is not int or not 1 <= payload["max_tokens"] <= 8192
    ):
        raise ValueError("Unsupported Qwen request features")
    if not payload["messages"] or not all(
        set(m) == {"role", "content"} and m["role"] in {"system", "user", "assistant"}
        and isinstance(m["content"], str) for m in payload["messages"]
    ):
        raise ValueError("Only plain text Qwen messages are budgeted")
    return CONTEXT_CEILING
