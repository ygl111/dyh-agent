"""Local-only encrypted Provider response inspection and Pydantic replay."""
from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from resumematch.core.config import get_settings
from resumematch.db.session import SessionLocal
from resumematch.models import LLMCallRecord, LLMCallResponse, LLMResponseReplayAudit
from resumematch.schemas.profile import ResumeProfileSchema
from resumematch.services.llm.json_parser import StructuredOutputError, parse_resume_profile
from resumematch.services.llm.response_crypto import LLMResponseCipher, verify_response_hash


def replay_task(task_id: str, *, actor: str = "local-operator") -> dict[str, Any]:
    settings = get_settings()
    cipher = LLMResponseCipher.from_file(settings.llm_response_encryption_key_file)
    output: list[dict[str, Any]] = []
    with SessionLocal() as session:
        rows = session.execute(
            select(LLMCallRecord, LLMCallResponse)
            .join(LLMCallResponse, LLMCallResponse.llm_call_record_id == LLMCallRecord.id)
            .where(
                LLMCallRecord.task_id == task_id,
                LLMCallRecord.purpose == "resume_extraction",
                LLMCallResponse.expires_at > datetime.now(UTC),
            )
            .order_by(LLMCallRecord.started_at, LLMCallRecord.attempt_no)
        ).all()
        for call, stored in rows:
            item: dict[str, Any] = {
                "provider": call.provider,
                "model": call.model,
                "attempt_no": call.attempt_no,
                "json_valid_at_capture": stored.json_valid,
                "schema_version_at_capture": call.schema_version,
            }
            try:
                aad = cipher.aad(
                    call_id=str(call.id), task_id=call.task_id,
                    provider=call.provider, model=call.model,
                )
                raw = cipher.decrypt(stored.ciphertext, stored.nonce, aad=aad)
                if not verify_response_hash(raw, stored.response_sha256):
                    raise ValueError("response hash mismatch")
                try:
                    parsed: ResumeProfileSchema = parse_resume_profile(raw)
                except StructuredOutputError as exc:
                    item["replay_status"] = "SCHEMA_INVALID"
                    item["error_code"] = exc.code
                    item["issues"] = exc.validation_issues
                    item["json_valid"] = exc.code != "INVALID_JSON"
                else:
                    item["replay_status"] = "SCHEMA_VALID"
                    item["json_valid"] = True
                    # Do not retain or emit the decoded profile values.
                    del parsed
            except Exception as exc:
                item["replay_status"] = "INTEGRITY_OR_DECRYPTION_FAILED"
                item["error_type"] = type(exc).__name__
            output.append(item)
        outcome = "COMPLETED" if rows else "NO_RESPONSE_FOUND"
        session.add(LLMResponseReplayAudit(
            task_id=task_id, actor=actor[:100], action="OFFLINE_SCHEMA_REPLAY",
            outcome=outcome, details_safe={"response_count": len(output)},
            created_at=datetime.now(UTC),
        ))
        session.commit()
    return {"task_id": task_id, "replay_mode": "OFFLINE_NO_PROVIDER_CALL", "results": output}


def purge_expired_responses() -> int:
    with SessionLocal() as session:
        count = session.query(LLMCallResponse).filter(
            LLMCallResponse.expires_at <= datetime.now(UTC)
        ).delete(synchronize_session=False)
        session.commit()
        return count


def delete_task_responses(task_id: str, *, actor: str) -> int:
    with SessionLocal() as session:
        call_ids = select(LLMCallRecord.id).where(
            LLMCallRecord.task_id == task_id,
            LLMCallRecord.purpose == "resume_extraction",
        )
        count = session.query(LLMCallResponse).filter(
            LLMCallResponse.llm_call_record_id.in_(call_ids)
        ).delete(synchronize_session=False)
        session.add(LLMResponseReplayAudit(
            task_id=task_id, actor=actor[:100], action="EARLY_DELETE",
            outcome="COMPLETED", details_safe={"deleted_response_count": count},
            created_at=datetime.now(UTC),
        ))
        session.commit()
        return count


def main() -> None:
    parser = argparse.ArgumentParser(prog="resumematch-llm-diagnostics")
    subparsers = parser.add_subparsers(dest="command", required=True)
    replay = subparsers.add_parser("replay")
    replay.add_argument("--task-id", required=True)
    replay.add_argument("--actor", default="local-operator")
    delete = subparsers.add_parser("delete")
    delete.add_argument("--task-id", required=True)
    delete.add_argument("--actor", default="local-operator")
    args = parser.parse_args()
    if args.command == "replay":
        print(json.dumps(replay_task(args.task_id, actor=args.actor), ensure_ascii=False))
    elif args.command == "delete":
        print(json.dumps({
            "task_id": args.task_id,
            "deleted_response_count": delete_task_responses(args.task_id, actor=args.actor),
        }, ensure_ascii=False))


if __name__ == "__main__":
    main()
