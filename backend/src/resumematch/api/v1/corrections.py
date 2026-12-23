import copy
import hashlib
import json
from uuid import UUID

from fastapi import APIRouter, status
from pydantic import ValidationError
from sqlalchemy import func, select

from resumematch.api.deps import AppSettings, CurrentUser, DbSession
from resumematch.core.errors import AppError
from resumematch.core.security import DataProtector
from resumematch.models import ProfileCorrection, ResumeDocument, ResumeProfile, ResumeTextBlock
from resumematch.models.enums import ProfileSource, ValidationStatus
from resumematch.schemas.matching import ProfileCorrectionRequest, ProfileCorrectionResponse
from resumematch.schemas.profile import ResumeProfileSchema
from resumematch.services.extraction.extractor import EvidenceBlock, validate_evidence
from resumematch.services.llm.json_parser import StructuredOutputError


router = APIRouter(prefix="/resumes", tags=["resume-corrections"])
SENSITIVE_PATH_PARTS = {"age", "gender", "sex", "race", "ethnicity", "religion",
                        "marital_status", "health", "disability", "photo"}


def _pointer_set(document: object, pointer: str, value: object) -> tuple[object, object]:
    parts = [part.replace("~1", "/").replace("~0", "~") for part in pointer.split("/")[1:]]
    if any(part.casefold() in SENSITIVE_PATH_PARTS for part in parts):
        raise AppError("SENSITIVE_FIELD_FORBIDDEN", "Sensitive attributes cannot be added", 422)
    current = document
    for part in parts[:-1]:
        try:
            current = current[int(part)] if isinstance(current, list) else current[part]
        except (KeyError, IndexError, ValueError, TypeError) as exc:
            raise AppError("INVALID_FIELD_PATH", "Correction field path does not exist", 422) from exc
    try:
        if isinstance(current, list):
            index = int(parts[-1])
            old_value = current[index]
            current[index] = value
        else:
            if parts[-1] not in current:
                raise KeyError(parts[-1])
            old_value = current[parts[-1]]
            current[parts[-1]] = value
    except (KeyError, IndexError, ValueError, TypeError) as exc:
        raise AppError("INVALID_FIELD_PATH", "Correction field path does not exist", 422) from exc
    return document, old_value


def _hash(value: object) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     default=str).encode()).hexdigest()


@router.post("/{resume_id}/corrections", response_model=ProfileCorrectionResponse,
             status_code=status.HTTP_201_CREATED)
def correct(resume_id: UUID, payload: ProfileCorrectionRequest, session: DbSession,
            settings: AppSettings,
            user: CurrentUser) -> ProfileCorrectionResponse:
    document = session.scalar(select(ResumeDocument).where(
        ResumeDocument.id == resume_id, ResumeDocument.organization_id == user.organization_id,
        ResumeDocument.deleted_at.is_(None)))
    if document is None:
        raise AppError("RESUME_NOT_FOUND", "Resume was not found", 404)
    current = session.scalar(select(ResumeProfile).where(
        ResumeProfile.candidate_id == document.candidate_id,
        ResumeProfile.organization_id == user.organization_id,
        ResumeProfile.is_current.is_(True)).with_for_update())
    if current is None:
        raise AppError("RESUME_PROFILE_NOT_READY", "Resume structured data is not ready", 409)
    updated = copy.deepcopy(current.profile_json)
    _, old_value = _pointer_set(updated, payload.field_path, payload.new_value)
    try:
        validated = ResumeProfileSchema.model_validate(updated)
        protector = DataProtector.from_settings(settings)
        blocks = list(session.scalars(select(ResumeTextBlock).where(
            ResumeTextBlock.parse_run_id == current.parse_run_id)))
        validate_evidence(validated, [EvidenceBlock(
            id=block.id,
            location=block.location_id,
            text=protector.decrypt_text(block.text_enc),
        ) for block in blocks])
    except (ValidationError, StructuredOutputError, ValueError) as exc:
        raise AppError(
            "PROFILE_CORRECTION_INVALID",
            "The correction violates the resume schema or its source evidence",
            422,
        ) from exc
    version_no = (session.scalar(select(func.max(ResumeProfile.version_no)).where(
        ResumeProfile.candidate_id == current.candidate_id)) or current.version_no) + 1
    current.is_current = False
    new_profile = ResumeProfile(
        organization_id=current.organization_id, candidate_id=current.candidate_id,
        parse_run_id=current.parse_run_id, version_no=version_no, parent_profile_id=current.id,
        source_type=ProfileSource.HUMAN.value, schema_version=current.schema_version,
        prompt_version=current.prompt_version, provider=current.provider, model=current.model,
        profile_json=validated.model_dump(mode="json"),
        validation_status=ValidationStatus.VALID.value, validation_issues=[], is_current=True,
        created_by=user.id,
    )
    session.add(new_profile)
    session.flush()
    session.add(ProfileCorrection(profile_id=new_profile.id, field_path=payload.field_path,
                                  change_type="REPLACE", old_value_hash=_hash(old_value),
                                  new_value_hash=_hash(payload.new_value), reason=payload.reason,
                                  reviewer_id=user.id))
    session.commit()
    return ProfileCorrectionResponse(profile_id=new_profile.id, version_no=version_no,
                                     field_path=payload.field_path,
                                     validation_status=ValidationStatus.VALID.value)
