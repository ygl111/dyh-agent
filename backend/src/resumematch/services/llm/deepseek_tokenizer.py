"""Offline DeepSeek V4.1 tokenizer and conservative text-chat request counter.

The official tokenizer estimates text tokens. DeepSeek documents that server
accounting may differ slightly; callers therefore add an explicit margin and
must still reconcile against returned usage.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from functools import lru_cache
from typing import Any

from tokenizers import Tokenizer


EXPECTED_MODEL_ALIAS = "deepseek-flash"
EXPECTED_MODEL_VERSION = "DeepSeek-V4.1-Flash-1017"
EXPECTED_REPOSITORY_REVISION = "08c8657f02291e11b6f6b63e0e16014f8e748518"
EXPECTED_TOKENIZER_SHA256 = "c90dfa01249db1be4245780a052ede752e1361c612ac6d08e2bdada7d599476b"
DEFAULT_SAFETY_MARGIN_TOKENS = 512

_BOS = "<｜begin▁of▁sentence｜>"
_SYSTEM = "<｜System｜>"
_USER = "<｜User｜>"
_ASSISTANT = "<｜Assistant｜>"
_END = "<｜end▁of▁sentence｜>"
_THINK = "<think>"
_RESPONSE_FORMAT_PREFIX = (
    "## Response Format:\n\nYou MUST strictly adhere to the following schema to reply:\n"
)
_REASONING_PREFIX = (
    "Reasoning Effort: 100 (range 1-100, the higher the value, "
    "the more thorough the reasoning)\n\n"
)


@dataclass(frozen=True, slots=True)
class TokenCount:
    model_version: str
    raw_input_tokens: int
    safety_margin_tokens: int
    reserved_input_tokens: int
    rendered_characters: int


class DeepSeekTokenizerError(ValueError):
    """Raised when model/version or payload cannot be safely tokenized."""


class DeepSeekV41Tokenizer:
    """Load a pinned local tokenizer and count the full text chat envelope."""

    def __init__(
        self,
        model_dir: Path | str,
        *,
        safety_margin_tokens: int | None = None,
    ) -> None:
        self.model_dir = Path(model_dir)
        self.manifest = self._load_and_verify_manifest()
        margin = safety_margin_tokens
        if margin is None:
            margin = int(self.manifest.get("safety_margin_tokens", DEFAULT_SAFETY_MARGIN_TOKENS))
        if margin < 0:
            raise DeepSeekTokenizerError("Tokenizer safety margin must be non-negative")
        self.safety_margin_tokens = margin
        self.tokenizer = Tokenizer.from_file(str(self.model_dir / "tokenizer.json"))
        self._verify_chat_tokens()

    def _load_and_verify_manifest(self) -> dict[str, Any]:
        path = self.model_dir / "provenance.json"
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise DeepSeekTokenizerError("Pinned DeepSeek tokenizer provenance is unavailable") from exc
        if (
            manifest.get("api_model_alias") != EXPECTED_MODEL_ALIAS
            or manifest.get("model_version") != EXPECTED_MODEL_VERSION
            or manifest.get("repository_revision") != EXPECTED_REPOSITORY_REVISION
        ):
            raise DeepSeekTokenizerError("Tokenizer provenance does not match deepseek-flash V4.1-Flash-1017")
        tokenizer_path = self.model_dir / "tokenizer.json"
        try:
            digest = hashlib.sha256(tokenizer_path.read_bytes()).hexdigest()
        except OSError as exc:
            raise DeepSeekTokenizerError("Pinned DeepSeek tokenizer file is unavailable") from exc
        expected_digest = manifest.get("tokenizer_json_sha256")
        if digest != EXPECTED_TOKENIZER_SHA256 or digest != expected_digest:
            raise DeepSeekTokenizerError("DeepSeek tokenizer checksum mismatch")
        return manifest

    def _verify_chat_tokens(self) -> None:
        vocab = self.tokenizer.get_vocab()
        required = (_BOS, _SYSTEM, _USER, _ASSISTANT, _END, _THINK)
        absent = [token for token in required if token not in vocab]
        if absent:
            raise DeepSeekTokenizerError("Tokenizer is missing V4.1 chat special tokens")
        if vocab[_SYSTEM] != 128799:
            raise DeepSeekTokenizerError("Tokenizer chat token IDs do not match the pinned V4.1 model")

    @staticmethod
    def render_chat_payload(payload: dict[str, Any]) -> str:
        """Render the supported OpenAI Chat Completions text-only subset.

        Unknown top-level/message fields are rejected: silently omitting a
        billable request field would make the estimate unsafe.
        """
        allowed_top = {"model", "messages", "response_format", "temperature", "max_tokens", "stream"}
        if set(payload) - allowed_top:
            raise DeepSeekTokenizerError("Unsupported Chat Completions fields prevent safe tokenization")
        messages = payload.get("messages")
        if not isinstance(messages, list) or not messages:
            raise DeepSeekTokenizerError("Chat Completions payload must contain messages")
        if payload.get("stream") is not False:
            raise DeepSeekTokenizerError("Only non-streaming Chat Completions requests are supported")
        rendered = [_BOS, _SYSTEM, _REASONING_PREFIX]
        for index, message in enumerate(messages):
            if not isinstance(message, dict) or set(message) != {"role", "content"}:
                raise DeepSeekTokenizerError("Unsupported message shape prevents safe tokenization")
            role = message["role"]
            content = message["content"]
            if role not in {"system", "user", "assistant"} or not isinstance(content, str):
                raise DeepSeekTokenizerError("Only text system/user/assistant messages are supported")
            if role == "system":
                if index > 0:
                    rendered.append(_SYSTEM)
                rendered.append(content)
                response_format = payload.get("response_format") if index == 0 else None
                if response_format is not None:
                    if not isinstance(response_format, dict):
                        raise DeepSeekTokenizerError("Unsupported response_format prevents safe tokenization")
                    rendered.extend(("\n\n", _RESPONSE_FORMAT_PREFIX,
                                     json.dumps(response_format, ensure_ascii=False, sort_keys=True)))
            elif role == "user":
                rendered.extend((_USER, content))
            else:
                rendered.extend((_ASSISTANT, content, _END))
        rendered.extend((_ASSISTANT, _THINK))
        return "".join(rendered)

    def count_payload(self, model: str, payload: dict[str, Any]) -> TokenCount:
        if model != EXPECTED_MODEL_ALIAS or payload.get("model") != EXPECTED_MODEL_ALIAS:
            raise DeepSeekTokenizerError("Pinned tokenizer is only approved for deepseek-flash")
        rendered = self.render_chat_payload(payload)
        raw_count = len(self.tokenizer.encode(rendered, add_special_tokens=False).ids)
        return TokenCount(
            model_version=EXPECTED_MODEL_VERSION,
            raw_input_tokens=raw_count,
            safety_margin_tokens=self.safety_margin_tokens,
            reserved_input_tokens=raw_count + self.safety_margin_tokens,
            rendered_characters=len(rendered),
        )

    def upper_bound(self, provider: str, model: str, payload: dict[str, Any]) -> int:
        if provider.lower() != "deepseek":
            raise DeepSeekTokenizerError("DeepSeek tokenizer cannot count another Provider")
        return self.count_payload(model, payload).reserved_input_tokens


@lru_cache(maxsize=4)
def get_deepseek_tokenizer(model_dir: str | Path) -> DeepSeekV41Tokenizer:
    """Load each pinned tokenizer once per process for backend/worker reuse."""
    return DeepSeekV41Tokenizer(Path(model_dir))


def max_input_tokens_for_budget(
    *, remaining_budget: str | int | float,
    input_price_per_million: str | int | float,
    output_price_per_million: str | int | float,
    output_tokens: int,
    attempts_remaining: int = 1,
    safety_margin_tokens: int = DEFAULT_SAFETY_MARGIN_TOKENS,
) -> int:
    """Return raw tokenizer tokens allowed per equally reserved attempt.

    Output reservation and token margin are included. `attempts_remaining`
    conservatively allocates the remaining batch budget equally to each future
    attempt; it does not assert anything about vendor invoices.
    """
    from decimal import Decimal, ROUND_FLOOR

    budget = Decimal(str(remaining_budget))
    input_rate = Decimal(str(input_price_per_million))
    output_rate = Decimal(str(output_price_per_million))
    if input_rate <= 0 or output_rate < 0 or output_tokens < 1 or attempts_remaining < 1:
        raise ValueError("Invalid budget/token price inputs")
    if budget <= 0:
        return 0
    per_attempt_budget = budget / attempts_remaining
    output_cost = Decimal(output_tokens) * output_rate / Decimal(1_000_000)
    token_budget = (per_attempt_budget - output_cost) * Decimal(1_000_000) / input_rate
    return max(0, int(token_budget.to_integral_value(rounding=ROUND_FLOOR)) - safety_margin_tokens)
