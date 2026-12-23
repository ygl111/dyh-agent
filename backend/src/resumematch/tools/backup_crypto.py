import argparse
import io
import os
import sys
import tempfile
from pathlib import Path
from typing import BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC


MAGIC = b"RESUMEMATCH-AES256-GCM-V1\n"
SALT_SIZE = 16
NONCE_SIZE = 12
TAG_SIZE = 16
PBKDF2_ITERATIONS = 600_000
CHUNK_SIZE = 1024 * 1024


class BackupCryptoError(ValueError):
    pass


def _derive_key(passphrase: bytes, salt: bytes) -> bytes:
    if len(passphrase) < 16:
        raise BackupCryptoError("Backup passphrase must contain at least 16 bytes")
    return PBKDF2HMAC(
        algorithm=hashes.SHA256(), length=32, salt=salt, iterations=PBKDF2_ITERATIONS
    ).derive(passphrase)


def encrypt_stream(source: BinaryIO, target: BinaryIO, passphrase: bytes) -> None:
    salt = os.urandom(SALT_SIZE)
    nonce = os.urandom(NONCE_SIZE)
    header = MAGIC + salt + nonce
    encryptor = Cipher(algorithms.AES(_derive_key(passphrase, salt)), modes.GCM(nonce)).encryptor()
    encryptor.authenticate_additional_data(header)
    target.write(header)
    while chunk := source.read(CHUNK_SIZE):
        target.write(encryptor.update(chunk))
    target.write(encryptor.finalize())
    target.write(encryptor.tag)


def decrypt_stream(
    source: BinaryIO, target: BinaryIO | None, passphrase: bytes
) -> None:
    header = source.read(len(MAGIC) + SALT_SIZE + NONCE_SIZE)
    if len(header) != len(MAGIC) + SALT_SIZE + NONCE_SIZE or not header.startswith(MAGIC):
        raise BackupCryptoError("Invalid or truncated backup header")
    salt_start = len(MAGIC)
    salt = header[salt_start:salt_start + SALT_SIZE]
    nonce = header[salt_start + SALT_SIZE:]
    decryptor = Cipher(algorithms.AES(_derive_key(passphrase, salt)), modes.GCM(nonce)).decryptor()
    decryptor.authenticate_additional_data(header)

    # GCM does not authenticate plaintext until finalize_with_tag(). Stage the
    # plaintext privately so a bad/truncated tag can never leak bytes to a
    # restore pipeline (pg_restore/tar) before authentication succeeds.
    with tempfile.SpooledTemporaryFile(max_size=64 * 1024 * 1024, mode="w+b") as staged:
        pending = b""
        while chunk := source.read(CHUNK_SIZE):
            pending += chunk
            if len(pending) <= TAG_SIZE:
                continue
            ciphertext, pending = pending[:-TAG_SIZE], pending[-TAG_SIZE:]
            plaintext = decryptor.update(ciphertext)
            if target is not None:
                staged.write(plaintext)
        if len(pending) != TAG_SIZE:
            raise BackupCryptoError("Backup is truncated and has no authentication tag")
        try:
            plaintext = decryptor.finalize_with_tag(pending)
        except InvalidTag as exc:
            raise BackupCryptoError("Backup authentication failed") from exc
        if target is not None:
            staged.write(plaintext)
            staged.seek(0)
            while chunk := staged.read(CHUNK_SIZE):
                target.write(chunk)


def decrypt_runtime_key(source: BinaryIO, passphrase: bytes) -> bytes:
    target = io.BytesIO()
    decrypt_stream(source, target, passphrase)
    key = target.getvalue()
    if len(key) != 32:
        raise BackupCryptoError("Encrypted runtime key backup must contain exactly 32 bytes")
    return key


def restore_runtime_key(source: BinaryIO, passphrase: bytes, output: Path) -> None:
    """Atomically restore a 32-byte key; only the final target is plaintext."""
    key = decrypt_runtime_key(source, passphrase)
    if not output.parent.is_dir():
        raise BackupCryptoError("Runtime key destination directory does not exist")
    fd, temporary_name = tempfile.mkstemp(prefix=".runtime-key-restore-", dir=output.parent)
    temporary = Path(temporary_name)
    try:
        if os.name != "nt":
            os.chmod(temporary, 0o600)
        with os.fdopen(fd, "wb") as target:
            target.write(key)
            target.flush()
            os.fsync(target.fileno())
        os.replace(temporary, output)
        if os.name != "nt":
            os.chmod(output, 0o600)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        temporary.unlink(missing_ok=True)
        raise


def _read_passphrase(path: Path) -> bytes:
    value = path.read_bytes().strip()
    if len(value) < 16:
        raise BackupCryptoError("Backup passphrase file is missing or too short")
    return value


def main() -> None:
    parser = argparse.ArgumentParser(prog="resumematch-backup-crypto")
    parser.add_argument("mode", choices=("encrypt", "decrypt", "verify", "verify-key", "decrypt-key"))
    parser.add_argument("--passphrase-file", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        passphrase = _read_passphrase(args.passphrase_file)
        if args.mode == "encrypt":
            encrypt_stream(sys.stdin.buffer, sys.stdout.buffer, passphrase)
        elif args.mode == "decrypt-key":
            if args.output is None:
                raise BackupCryptoError("--output is required for decrypt-key")
            restore_runtime_key(sys.stdin.buffer, passphrase, args.output)
        elif args.mode == "verify-key":
            decrypt_runtime_key(sys.stdin.buffer, passphrase)
        else:
            target: BinaryIO | None = sys.stdout.buffer if args.mode == "decrypt" else None
            decrypt_stream(sys.stdin.buffer, target, passphrase)
    except (BackupCryptoError, OSError) as exc:
        print(f"Backup cryptography failed: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc


if __name__ == "__main__":
    main()
