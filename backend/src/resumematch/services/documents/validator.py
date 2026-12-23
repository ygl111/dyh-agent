from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from zipfile import BadZipFile, ZipFile

from resumematch.core.config import Settings
from resumematch.core.errors import AppError


PDF_MEDIA_TYPE = "application/pdf"
DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@dataclass(frozen=True, slots=True)
class ValidatedFileType:
    extension: str
    media_type: str


def validate_file(path: Path, original_filename: str, settings: Settings) -> ValidatedFileType:
    extension = Path(original_filename).suffix.lower()
    if extension not in {".pdf", ".docx"}:
        raise AppError("UNSUPPORTED_FILE_TYPE", "Only PDF and DOCX files are supported", 415)

    with path.open("rb") as stream:
        signature = stream.read(8)

    if extension == ".pdf":
        if not signature.startswith(b"%PDF-"):
            raise AppError("FILE_SIGNATURE_MISMATCH", "The file is not a valid PDF", 422)
        return ValidatedFileType(extension="pdf", media_type=PDF_MEDIA_TYPE)

    if not signature.startswith(b"PK"):
        raise AppError("FILE_SIGNATURE_MISMATCH", "The file is not a valid DOCX archive", 422)

    try:
        with ZipFile(path) as archive:
            infos = archive.infolist()
            if len(infos) > settings.docx_max_zip_entries:
                raise AppError("DOCX_ARCHIVE_LIMIT", "The DOCX contains too many archive entries", 422)
            names = {info.filename for info in infos}
            if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                raise AppError("INVALID_DOCX", "The archive does not contain a DOCX document", 422)
            total_uncompressed = 0
            for info in infos:
                normalized = PurePosixPath(info.filename)
                if normalized.is_absolute() or ".." in normalized.parts:
                    raise AppError("UNSAFE_DOCX_PATH", "The DOCX contains an unsafe archive path", 422)
                total_uncompressed += info.file_size
                if total_uncompressed > settings.docx_max_uncompressed_bytes:
                    raise AppError("DOCX_ARCHIVE_LIMIT", "The DOCX expands beyond the safety limit", 422)
                if info.filename.lower().endswith("vbaproject.bin"):
                    raise AppError("DOCX_MACRO_NOT_ALLOWED", "Macro-enabled documents are not accepted", 422)
    except BadZipFile as exc:
        raise AppError("INVALID_DOCX", "The DOCX archive is damaged", 422) from exc

    return ValidatedFileType(extension="docx", media_type=DOCX_MEDIA_TYPE)

