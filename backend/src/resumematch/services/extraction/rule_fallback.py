import re
from dataclasses import dataclass

from resumematch.schemas.profile import EvidenceRef, ResumeProfileSchema, SourcedValue
from resumematch.services.extraction.extractor import EvidenceBlock


EMAIL_PATTERN = re.compile(r"(?<![\w.+-])[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}(?![\w.-])", re.I)
PHONE_PATTERN = re.compile(r"(?<!\d)(?:\+?\d[\d ()-]{6,18}\d)(?!\d)")


@dataclass(frozen=True, slots=True)
class RuleFallbackOutcome:
    profile: ResumeProfileSchema
    extracted_count: int


def _first_match(pattern: re.Pattern[str], blocks: list[EvidenceBlock]) -> SourcedValue:
    for block in blocks:
        for match in pattern.finditer(block.text):
            value = match.group(0).strip()
            if pattern is PHONE_PATTERN:
                digits = re.sub(r"\D", "", value)
                if len(digits) < 8 or re.fullmatch(r"\d{4}\s*-\s*\d{4}", value):
                    continue
            return SourcedValue(value=value, evidence=[EvidenceRef(
                block_id=block.id, location=block.location, quote=value
            )])
    return SourcedValue(value=None, evidence=[])


def extract_safe_contact_fields(blocks: list[EvidenceBlock]) -> RuleFallbackOutcome:
    profile = ResumeProfileSchema.empty()
    profile.basic_information.email = _first_match(EMAIL_PATTERN, blocks)
    profile.basic_information.phone = _first_match(PHONE_PATTERN, blocks)
    count = sum(value.value is not None for value in (
        profile.basic_information.email,
        profile.basic_information.phone,
    ))
    return RuleFallbackOutcome(profile=profile, extracted_count=count)


def merge_with_existing(
    existing: ResumeProfileSchema | None,
    fallback: ResumeProfileSchema,
) -> ResumeProfileSchema:
    if existing is None:
        return fallback
    merged = existing.model_copy(deep=True)
    if merged.basic_information.email.value is None:
        merged.basic_information.email = fallback.basic_information.email
    if merged.basic_information.phone.value is None:
        merged.basic_information.phone = fallback.basic_information.phone
    return merged
