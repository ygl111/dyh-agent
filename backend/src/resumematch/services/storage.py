import hashlib
import os
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import UploadFile

from resumematch.core.config import Settings
from resumematch.core.errors import AppError


@dataclass(slots=True)
class StagedUpload:
    path: Path
    size_bytes: int
    sha256: str


class LocalStorage:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.root = settings.storage_root.resolve()
        self.uploads = settings.uploads_path.resolve()
        self.quarantine = settings.quarantine_path.resolve()
        self.uploads.mkdir(parents=True, exist_ok=True)
        self.quarantine.mkdir(parents=True, exist_ok=True)

    async def stage_upload(self, upload: UploadFile) -> StagedUpload:
        staged_path = self.quarantine / f"{uuid4()}.upload"
        digest = hashlib.sha256()
        size = 0
        try:
            with staged_path.open("xb") as target:
                while chunk := await upload.read(1024 * 1024):
                    size += len(chunk)
                    if size > self.settings.max_upload_size_bytes:
                        raise AppError("FILE_TOO_LARGE", "The file exceeds the upload size limit", 413)
                    digest.update(chunk)
                    target.write(chunk)
                target.flush()
                os.fsync(target.fileno())
            if size == 0:
                raise AppError("EMPTY_FILE", "The uploaded file is empty", 422)
            return StagedUpload(path=staged_path, size_bytes=size, sha256=digest.hexdigest())
        except Exception:
            staged_path.unlink(missing_ok=True)
            raise
        finally:
            await upload.close()

    def build_storage_key(self, organization_id: UUID, document_id: UUID, extension: str) -> str:
        return f"uploads/{organization_id}/{document_id}.{extension}"

    def commit_staged(self, staged: StagedUpload, storage_key: str) -> Path:
        destination = self.resolve_key(storage_key)
        destination.parent.mkdir(parents=True, exist_ok=True)
        os.replace(staged.path, destination)
        return destination

    def discard_staged(self, staged: StagedUpload) -> None:
        staged.path.unlink(missing_ok=True)

    def resolve_key(self, storage_key: str) -> Path:
        candidate = (self.root / storage_key).resolve()
        if self.root != candidate and self.root not in candidate.parents:
            raise AppError("INVALID_STORAGE_KEY", "The stored file path is invalid", 500)
        return candidate

    def delete(self, storage_key: str) -> None:
        self.resolve_key(storage_key).unlink(missing_ok=True)

