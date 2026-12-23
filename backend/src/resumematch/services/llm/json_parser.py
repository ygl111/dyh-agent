import json
import re

from pydantic import ValidationError

from resumematch.schemas.profile import SCHEMA_VERSION, ResumeProfileSchema


class StructuredOutputError(ValueError):
    def __init__(
        self, code: str, message: str, *, validation_issues: list[dict] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.safe_message = message
        self.validation_issues = validation_issues or []


def _candidate_json(raw: str) -> str:
    value = raw.strip()
    if value.startswith("```"):
        value = re.sub(r"^```(?:json)?\s*", "", value, flags=re.IGNORECASE)
        value = re.sub(r"\s*```$", "", value)
    try:
        json.loads(value)
        return value
    except json.JSONDecodeError:
        start = value.find("{")
        end = value.rfind("}")
        if start == -1 or end <= start:
            raise StructuredOutputError("INVALID_JSON", "The model output does not contain a JSON object")
        candidate = value[start : end + 1]
        candidate = re.sub(r",\s*([}\]])", r"\1", candidate)
        return candidate


def parse_json_object(raw: str) -> dict:
    """Parse a possibly fenced JSON object without applying a domain schema."""
    candidate = _candidate_json(raw)
    try:
        value = json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise StructuredOutputError("INVALID_JSON", "The model output is invalid JSON") from exc
    if not isinstance(value, dict):
        raise StructuredOutputError("INVALID_JSON", "The model output must be a JSON object")
    return value


def parse_resume_profile(raw: str) -> ResumeProfileSchema:
    candidate = _candidate_json(raw)
    # Some providers echo the request envelope version alongside the profile.
    # Strip only that exact top-level marker. An unexpected version, any other
    # extra field and all nested content still go through strict validation.
    if '"schema_version"' in candidate:
        envelope = parse_json_object(candidate)
        if envelope.get("schema_version") == SCHEMA_VERSION:
            del envelope["schema_version"]
            candidate = json.dumps(envelope, separators=(",", ":"))
    try:
        return ResumeProfileSchema.model_validate_json(candidate, strict=True)
    except ValidationError as exc:
        if any(error.get("type") == "json_invalid" for error in exc.errors()):
            raise StructuredOutputError("INVALID_JSON", "The model output is invalid JSON") from exc
        # Keep only structural diagnostics. Pydantic's `input` and `ctx` may
        # contain resume PII or verbatim model output and must not be persisted.
        issues = []
        safe_context_keys = {
            "expected", "given", "ge", "gt", "le", "lt", "multiple_of",
            "min_length", "max_length",
        }
        safe_messages = {
            "missing": "Field required",
            "string_type": "Input should be a valid string",
            "list_type": "Input should be a valid list",
            "dict_type": "Input should be a valid object",
            "int_type": "Input should be a valid integer",
            "float_type": "Input should be a valid number",
            "bool_type": "Input should be a valid boolean",
            "enum": "Input should be a valid enum member",
            "extra_forbidden": "Extra inputs are not permitted",
            "json_invalid": "Invalid JSON",
            "string_too_long": "String exceeds the maximum length",
            "string_too_short": "String is shorter than the minimum length",
            "value_error": "Value failed a schema validator",
        }
        for error in exc.errors(include_input=False, include_url=False)[:50]:
            error_type = str(error["type"])
            context = error.get("ctx") or {}
            safe_context = {
                str(key): value
                for key, value in context.items()
                if key in safe_context_keys
                and isinstance(value, (str, int, float, bool, type(None)))
            }
            issues.append({
                "loc": [part if isinstance(part, int) else str(part) for part in error["loc"]],
                "type": error_type,
                # Pydantic's message can echo attacker-controlled values. Keep
                # the stable class-level message and never persist error input.
                "msg": safe_messages.get(error_type, "Value failed schema validation"),
                **({"ctx": safe_context} if safe_context else {}),
            })
        raise StructuredOutputError(
            "SCHEMA_VALIDATION_FAILED",
            "The model output failed the resume schema validation",
            validation_issues=issues,
        ) from exc

