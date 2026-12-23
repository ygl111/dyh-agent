from pathlib import Path

import pymupdf as fitz

from resumematch.core.config import Settings
from resumematch.core.errors import AppError
from resumematch.services.documents.base import ParsedBlock, ParsedDocument


class PdfParser:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def parse(self, path: Path) -> ParsedDocument:
        try:
            document = fitz.open(path)
        except Exception as exc:
            raise AppError("INVALID_PDF", "The PDF file cannot be opened", 422) from exc

        try:
            if document.page_count == 0:
                raise AppError("EMPTY_DOCUMENT", "The PDF contains no pages", 422)
            if document.page_count > self.settings.max_pdf_pages:
                raise AppError("PDF_PAGE_LIMIT", "The PDF exceeds the configured page limit", 422)

            blocks: list[ParsedBlock] = []
            sequence = 0
            cursor = 0
            low_text_pages = 0
            image_pages = 0
            printable_by_page: list[int] = []

            for page_index in range(document.page_count):
                page = document.load_page(page_index)
                page_text = page.get_text("text")
                printable = sum(1 for char in page_text if char.isprintable() and not char.isspace())
                printable_by_page.append(printable)
                if printable < self.settings.pdf_scan_min_printable_chars_per_page:
                    low_text_pages += 1
                if page.get_images(full=True):
                    image_pages += 1

                for raw_block in page.get_text("blocks"):
                    block_text = str(raw_block[4]).strip()
                    if not block_text:
                        continue
                    sequence += 1
                    char_start = cursor
                    char_end = char_start + len(block_text)
                    blocks.append(
                        ParsedBlock(
                            sequence_no=sequence,
                            location_id=f"page:{page_index + 1}/block:{sequence}",
                            text=block_text,
                            block_type="PDF_BLOCK",
                            page_no=page_index + 1,
                            bbox=[float(raw_block[0]), float(raw_block[1]), float(raw_block[2]), float(raw_block[3])],
                            char_start=char_start,
                            char_end=char_end,
                        )
                    )
                    cursor = char_end + 1

            ratio = low_text_pages / document.page_count
            text_char_count = sum(len(block.text) for block in blocks)
            scan_suspected = ratio >= self.settings.pdf_scan_page_ratio and image_pages > 0
            if text_char_count == 0 and image_pages == 0:
                raise AppError("EMPTY_DOCUMENT", "The PDF contains no extractable text or images", 422)

            return ParsedDocument(
                blocks=blocks,
                page_count=document.page_count,
                text_char_count=text_char_count,
                scan_suspected=scan_suspected,
                ocr_required=scan_suspected and text_char_count < (
                    document.page_count * self.settings.pdf_scan_min_printable_chars_per_page
                ),
                quality_metrics={
                    "printable_chars_by_page": printable_by_page,
                    "low_text_page_ratio": ratio,
                    "image_page_count": image_pages,
                },
            )
        finally:
            document.close()

