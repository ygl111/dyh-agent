from pathlib import Path

from resumematch.core.config import Settings
from resumematch.core.errors import AppError
from resumematch.services.documents.base import ParsedDocument
from resumematch.services.documents.docx import DocxParser
from resumematch.services.documents.pdf import PdfParser


class ParserRegistry:
    def __init__(self, settings: Settings) -> None:
        self._parsers = {"pdf": PdfParser(settings), "docx": DocxParser()}

    def parse(self, path: Path, extension: str) -> ParsedDocument:
        parser = self._parsers.get(extension.lower())
        if parser is None:
            raise AppError("UNSUPPORTED_FILE_TYPE", "No parser is registered for this file type", 415)
        return parser.parse(path)

