"""AES-256-GCM protection for short-lived raw Provider responses."""
from __future__ import annotations

import hashlib
import os
import stat
from dataclasses import dataclass
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class ResponseCryptoError(ValueError):
    pass


def _private_readonly_mount(path: Path) -> bool:
    """Docker Desktop projects Windows ACL-protected files as root:0444.

    Restrict the exception to our fixed mount in a directory only the
    application user can traverse. Never accept arbitrary world-readable files.
    """
    expected = Path("/run/secrets/resumematch/llm-response-encryption.key")
    if path != expected or path.resolve(strict=True) != expected:
        return False
    parent = path.parent.stat()
    f = path.stat()
    return (
        parent.st_uid == os.geteuid()
        and stat.S_IMODE(parent.st_mode) == 0o700
        and f.st_uid == 0
        and stat.S_IMODE(f.st_mode) == 0o444
        and bool(os.statvfs(path).f_flag & os.ST_RDONLY)
    )


@dataclass(frozen=True, slots=True)
class EncryptedResponse:
    ciphertext: bytes
    nonce: bytes
    sha256: str


class LLMResponseCipher:
    """Uses a dedicated 32-byte runtime key; it is not a backup passphrase."""

    def __init__(self, key: bytes) -> None:
        if len(key) != 32:
            raise ResponseCryptoError("Runtime response key must be exactly 32 bytes")
        self._cipher = AESGCM(key)

    @classmethod
    def from_file(cls, path: Path | None) -> "LLMResponseCipher":
        if path is None or not path.is_file():
            raise ResponseCryptoError("Runtime response encryption key file is unavailable")
        try:
            mode = stat.S_IMODE(path.stat().st_mode)
            if os.name != "nt" and mode & 0o077 and not _private_readonly_mount(path):
                raise ResponseCryptoError("Runtime response key file permissions are too broad")
            key = path.read_bytes()
        except ResponseCryptoError:
            raise
        except OSError as exc:
            raise ResponseCryptoError("Runtime response encryption key file is unreadable") from exc
        return cls(key)

    @staticmethod
    def aad(*, call_id: str, task_id: str | None, provider: str, model: str) -> bytes:
        return "|".join((call_id, task_id or "", provider, model)).encode("utf-8")

    def encrypt(self, plaintext: str, *, aad: bytes) -> EncryptedResponse:
        raw = plaintext.encode("utf-8")
        nonce = os.urandom(12)
        return EncryptedResponse(
            self._cipher.encrypt(nonce, raw, aad), nonce, hashlib.sha256(raw).hexdigest()
        )

    def decrypt(self, ciphertext: bytes, nonce: bytes, *, aad: bytes) -> str:
        try:
            raw = self._cipher.decrypt(nonce, ciphertext, aad)
            return raw.decode("utf-8")
        except (InvalidTag, UnicodeDecodeError) as exc:
            raise ResponseCryptoError("Encrypted response integrity verification failed") from exc


def verify_response_hash(plaintext: str, expected_sha256: str) -> bool:
    return hashlib.sha256(plaintext.encode("utf-8")).hexdigest() == expected_sha256
