import hashlib
import json
import re
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from resumematch.models import JobRequirement, JobRequirementAudit, JobVersion


def _identity_key(requirement: JobRequirement) -> str:
    if requirement.skill_id is not None:
        return f"{requirement.requirement_type}:skill:{requirement.skill_id}"
    return f"{requirement.requirement_type}:sequence:{requirement.sequence_no}"


def requirement_snapshot(requirement: JobRequirement) -> dict:
    description = re.sub(r"\s+", " ", requirement.description).strip().casefold()
    content = {
        "requirement_type": requirement.requirement_type,
        "importance": requirement.importance,
        "description": requirement.description,
        "normalized_description": description,
        "skill_id": str(requirement.skill_id) if requirement.skill_id else None,
        "sequence_no": requirement.sequence_no,
        "min_years": str(requirement.min_years) if requirement.min_years is not None else None,
        "weight": str(requirement.weight),
        "config": requirement.config or {},
    }
    content_key = hashlib.sha256(json.dumps(
        [requirement.requirement_type, str(requirement.skill_id or ""), description],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")).hexdigest()
    return {**content, "identity_key": _identity_key(requirement), "content_key": content_key}


def _content_signature(state: dict) -> str:
    content = {key: value for key, value in state.items()
               if key not in {"identity_key", "content_key", "sequence_no"}}
    return json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _record(
    session: Session,
    *,
    organization_id: UUID,
    job_version_id: UUID,
    previous_job_version_id: UUID | None,
    requirement_id: UUID,
    related_requirement_id: UUID | None,
    operation_type: str,
    before_state: dict | None,
    after_state: dict | None,
    actor_user_id: UUID,
) -> None:
    session.add(JobRequirementAudit(
        organization_id=organization_id,
        job_version_id=job_version_id,
        previous_job_version_id=previous_job_version_id,
        requirement_id=requirement_id,
        related_requirement_id=related_requirement_id,
        operation_type=operation_type,
        before_state=before_state,
        after_state=after_state,
        actor_user_id=actor_user_id,
    ))


def record_initial_requirements(
    session: Session,
    *,
    organization_id: UUID,
    version: JobVersion,
    requirements: list[JobRequirement],
    actor_user_id: UUID,
) -> None:
    for requirement in requirements:
        _record(
            session,
            organization_id=organization_id,
            job_version_id=version.id,
            previous_job_version_id=None,
            requirement_id=requirement.id,
            related_requirement_id=None,
            operation_type="CREATE",
            before_state=None,
            after_state=requirement_snapshot(requirement),
            actor_user_id=actor_user_id,
        )


def record_requirement_version_changes(
    session: Session,
    *,
    organization_id: UUID,
    job_id: UUID,
    previous_version: JobVersion,
    new_version: JobVersion,
    new_requirements: list[JobRequirement],
    actor_user_id: UUID,
) -> None:
    """Append logical changes between immutable job-version requirement sets."""
    old_requirements = list(previous_version.requirements)
    old_states = {item.id: requirement_snapshot(item) for item in old_requirements}
    new_states = {item.id: requirement_snapshot(item) for item in new_requirements}
    unmatched_old = set(old_states)
    unmatched_new = set(new_states)

    old_by_signature: dict[str, list[UUID]] = {}
    for requirement_id, state in old_states.items():
        old_by_signature.setdefault(_content_signature(state), []).append(requirement_id)
    for requirement_id, state in new_states.items():
        candidates = old_by_signature.get(_content_signature(state), [])
        previous_id = next((value for value in candidates if value in unmatched_old), None)
        if previous_id is not None:
            unmatched_old.remove(previous_id)
            unmatched_new.remove(requirement_id)

    old_by_identity: dict[str, list[UUID]] = {}
    new_by_identity: dict[str, list[UUID]] = {}
    for requirement_id in unmatched_old:
        old_by_identity.setdefault(old_states[requirement_id]["identity_key"], []).append(requirement_id)
    for requirement_id in unmatched_new:
        new_by_identity.setdefault(new_states[requirement_id]["identity_key"], []).append(requirement_id)

    for identity, old_ids in old_by_identity.items():
        new_ids = new_by_identity.get(identity, [])
        while old_ids and new_ids:
            previous_id = old_ids.pop(0)
            requirement_id = new_ids.pop(0)
            unmatched_old.remove(previous_id)
            unmatched_new.remove(requirement_id)
            _record(
                session,
                organization_id=organization_id,
                job_version_id=new_version.id,
                previous_job_version_id=previous_version.id,
                requirement_id=requirement_id,
                related_requirement_id=previous_id,
                operation_type="MODIFY",
                before_state=old_states[previous_id],
                after_state=new_states[requirement_id],
                actor_user_id=actor_user_id,
            )

    deleted_history = list(session.scalars(
        select(JobRequirementAudit)
        .join(JobVersion, JobVersion.id == JobRequirementAudit.job_version_id)
        .where(
            JobVersion.job_id == job_id,
            JobRequirementAudit.organization_id == organization_id,
            JobRequirementAudit.operation_type == "DELETE",
        )
        .order_by(JobRequirementAudit.changed_at.desc())
    ))
    deleted_by_key: dict[str, JobRequirementAudit] = {}
    for audit in deleted_history:
        if audit.before_state:
            for key in (audit.before_state.get("identity_key"),
                        audit.before_state.get("content_key")):
                if key:
                    deleted_by_key.setdefault(key, audit)

    for requirement_id in sorted(unmatched_new, key=lambda value: new_states[value]["sequence_no"]):
        state = new_states[requirement_id]
        prior_delete = deleted_by_key.get(state["identity_key"]) or deleted_by_key.get(state["content_key"])
        _record(
            session,
            organization_id=organization_id,
            job_version_id=new_version.id,
            previous_job_version_id=previous_version.id,
            requirement_id=requirement_id,
            related_requirement_id=(prior_delete.requirement_id if prior_delete else None),
            operation_type="RESTORE" if prior_delete else "CREATE",
            before_state=prior_delete.before_state if prior_delete else None,
            after_state=state,
            actor_user_id=actor_user_id,
        )

    for requirement_id in sorted(unmatched_old, key=lambda value: old_states[value]["sequence_no"]):
        state = old_states[requirement_id]
        _record(
            session,
            organization_id=organization_id,
            job_version_id=new_version.id,
            previous_job_version_id=previous_version.id,
            requirement_id=requirement_id,
            related_requirement_id=None,
            operation_type="DELETE",
            before_state=state,
            after_state=None,
            actor_user_id=actor_user_id,
        )
