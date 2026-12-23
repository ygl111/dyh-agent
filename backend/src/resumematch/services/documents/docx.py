from pathlib import Path

from docx import Document

from resumematch.core.errors import AppError
from resumematch.services.documents.base import ParsedBlock, ParsedDocument


class DocxParser:
    def parse(self, path: Path) -> ParsedDocument:
        try:
            document = Document(path)
        except Exception as exc:
            raise AppError("INVALID_DOCX", "The DOCX file cannot be opened", 422) from exc

        blocks: list[ParsedBlock] = []
        sequence = 0
        cursor = 0

        for paragraph_index, paragraph in enumerate(document.paragraphs, start=1):
            content = paragraph.text.strip()
            if not content:
                continue
            sequence += 1
            end = cursor + len(content)
            blocks.append(
                ParsedBlock(
                    sequence_no=sequence,
                    location_id=f"paragraph:{paragraph_index:04d}",
                    text=content,
                    block_type="PARAGRAPH",
                    char_start=cursor,
                    char_end=end,
                )
            )
            cursor = end + 1

        for table_index, table in enumerate(document.tables, start=1):
            for row_index, row in enumerate(table.rows, start=1):
                for cell_index, cell in enumerate(row.cells, start=1):
                    content = cell.text.strip()
                    if not content:
                        continue
                    sequence += 1
                    end = cursor + len(content)
                    blocks.append(
                        ParsedBlock(
                            sequence_no=sequence,
                            location_id=(
                                f"table:{table_index:04d}/row:{row_index:04d}/cell:{cell_index:04d}"
                            ),
                            text=content,
                            block_type="TABLE_CELL",
                            char_start=cursor,
                            char_end=end,
                        )
                    )
                    cursor = end + 1

        text_char_count = sum(len(block.text) for block in blocks)
        if text_char_count == 0:
            raise AppError("EMPTY_DOCUMENT", "The DOCX contains no extractable text", 422)

        return ParsedDocument(
            blocks=blocks,
            page_count=0,
            text_char_count=text_char_count,
            quality_metrics={"paragraph_count": len(document.paragraphs), "table_count": len(document.tables)},
        )

