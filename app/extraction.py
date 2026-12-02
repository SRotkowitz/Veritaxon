from __future__ import annotations

from pathlib import Path

import fitz
from docx import Document as DocxDocument

from app.database import Database


class ExtractionError(Exception):
    pass


ExtractionRecord = tuple[int | None, str, str, bool]


class DocumentExtractor:
    def __init__(self, database: Database) -> None:
        self.database = database

    def extract_document(self, document_id: str) -> list[ExtractionRecord]:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT id, case_id, original_filename, file_type, storage_location FROM documents WHERE id = ?",
                (document_id,),
            ).fetchone()
        if row is None:
            raise ExtractionError("Document metadata was not found")

        case_id = int(row["case_id"])
        file_type = str(row["file_type"])
        storage_location = Path(str(row["storage_location"]))
        if not storage_location.is_file():
            raise ExtractionError("Stored document file was not found")

        try:
            if file_type == "txt":
                records = self._extract_txt(document_id, storage_location)
            elif file_type == "pdf":
                records = self._extract_pdf(document_id, storage_location)
            elif file_type == "docx":
                records = self._extract_docx(document_id, storage_location)
            else:
                raise ExtractionError("Unsupported document type")
        except ExtractionError:
            raise
        except Exception as exc:
            raise ExtractionError("Local document extraction failed") from exc

        has_text = any(text.strip() for _, _, text, _ in records)
        needs_ocr = any(requires_ocr for _, _, _, requires_ocr in records)
        if not has_text and not needs_ocr:
            raise ExtractionError("No text could be extracted")
        return records

    def extract_and_store(self, document_id: str) -> list:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT case_id FROM documents WHERE id = ?",
                (document_id,),
            ).fetchone()
        if row is None:
            raise ExtractionError("Document metadata was not found")

        case_id = int(row["case_id"])
        try:
            records = self.extract_document(document_id)
            status = self._status_for_records(records)
            error = ""
            if status == "needs_ocr":
                error = "Scanned document detected; OCR is required for text extraction"
            elif status == "partial":
                error = "Some pages require OCR; extractable text was stored for the remaining pages"
            self.database.replace_extracted_text(
                document_id,
                case_id,
                records,
                status=status,
                error=error,
            )
            return self.database.list_extracted_text(document_id)
        except ExtractionError as exc:
            self.database.replace_extracted_text(
                document_id,
                case_id,
                [],
                status="failed",
                error=str(exc),
            )
            raise

    @staticmethod
    def _status_for_records(records: list[ExtractionRecord]) -> str:
        has_text = any(text.strip() for _, _, text, _ in records)
        needs_ocr = any(requires_ocr for _, _, _, requires_ocr in records)
        if needs_ocr and not has_text:
            return "needs_ocr"
        if needs_ocr and has_text:
            return "partial"
        return "extracted"

    def _extract_txt(self, document_id: str, path: Path) -> list[ExtractionRecord]:
        data = path.read_bytes()
        if not data:
            raise ExtractionError("TXT document is empty")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ExtractionError("TXT document is not valid UTF-8") from exc
        text = text.strip()
        if not text:
            raise ExtractionError("TXT document contains no text")
        return [(None, f"Document {document_id} — TXT", text, False)]

    def _extract_pdf(self, document_id: str, path: Path) -> list[ExtractionRecord]:
        records: list[ExtractionRecord] = []
        try:
            with fitz.open(path) as pdf:
                for index in range(pdf.page_count):
                    page = pdf.load_page(index)
                    text = page.get_text("text").strip()
                    requires_ocr = self._page_requires_ocr(page, text)
                    page_number = index + 1
                    if requires_ocr:
                        label = f"Document {document_id} — Page {page_number} (OCR required)"
                    else:
                        label = f"Document {document_id} — Page {page_number}"
                    records.append((page_number, label, text, requires_ocr))
        except ExtractionError:
            raise
        except Exception as exc:
            raise ExtractionError("PDF text extraction failed") from exc
        if not records:
            raise ExtractionError("PDF has no pages")
        return records

    @staticmethod
    def _page_requires_ocr(page: fitz.Page, text: str) -> bool:
        if text:
            return False
        if page.get_images(full=True):
            return True
        try:
            blocks = page.get_text("dict").get("blocks", [])
        except Exception:
            return False
        return any(isinstance(block, dict) and block.get("type") == 1 for block in blocks)

    def _extract_docx(self, document_id: str, path: Path) -> list[ExtractionRecord]:
        try:
            doc = DocxDocument(str(path))
            paragraphs = []

            for child in doc.element.body.iterchildren():
                if child.tag.endswith("}p"):
                    from docx.text.paragraph import Paragraph
                    paragraph = Paragraph(child, doc)
                    text = paragraph.text.strip()
                    if text:
                        paragraphs.append(text)
                elif child.tag.endswith("}tbl"):
                    from docx.table import Table
                    table = Table(child, doc)
                    for row in table.rows:
                        values = [cell.text.strip() for cell in row.cells]
                        values = [value for value in values if value]
                        if values:
                            paragraphs.append(" | ".join(values))

        except Exception as exc:
            raise ExtractionError("DOCX text extraction failed") from exc

        text = "\n".join(paragraphs).strip()
        if not text:
            raise ExtractionError("DOCX document contains no extracted text")
        return [(None, f"Document {document_id} — DOCX (no reliable page mapping)", text, False)]
