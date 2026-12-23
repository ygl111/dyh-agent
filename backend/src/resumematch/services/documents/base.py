from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol


PARSER_VERSION = "document-parser-v1"


@dataclass(slots=True)
class ParsedBlock:
    sequence_no: int
    location_id: str
    text: str
    block_type: str
    page_no: int | None = None
    bbox: list[float] | None = None
    source: str = "NATIVE"
    confidence: float | None = None
    char_start: int = 0
    char_end: int = 0


@dataclass(slots=True)
class ParsedDocument:
    blocks: list[ParsedBlock]
    page_count: int
    text_char_count: int
    scan_suspected: bool = False
    ocr_required: bool = False
    quality_metrics: dict[str, object] = field(default_factory=dict)

    @property
    def full_text(self) -> str:
        return "\n".join(block.text for block in self.blocks)


class DocumentParser(Protocol):
    def parse(self, path: Path) -> ParsedDocument: ...


class OcrEngine(Protocol):
    @property
    def version(self) -> str: ...

    def extract(self, path: Path) -> ParsedDocument: ...


class OcrNotConfigured:
    @property
    def version(self) -> str:
        return "not-configured"

    def extract(self, path: Path) -> ParsedDocument:
        raise RuntimeError("OCR is not configured in stage 1")

