from pathlib import Path

import fitz
import pytest
from docx import Document as DocxDocument

from app.database import Database
from app.documents import DocumentService
from app.extraction import DocumentExtractor, ExtractionError


def create_case_with_file(tmp_path: Path, filename: str, content: bytes):
    database = Database(tmp_path / "test.db")
    database.initialize()
    case = database.create_case("Extraction Case", "Synthetic")
    service = DocumentService(database, tmp_path / "documents", 1024 * 1024)
    document = service.upload(case.id, filename, content)
    return database, document


def test_txt_extraction_persists(tmp_path: Path) -> None:
    database, document = create_case_with_file(tmp_path, "memo.txt", b"Synthetic TXT evidence\n")

    records = DocumentExtractor(database).extract_and_store(document.id)

    assert len(records) == 1
    assert records[0].page_number is None
    assert "TXT" in records[0].source_label
    assert "Synthetic TXT evidence" in records[0].text_content


def test_pdf_page_extraction(tmp_path: Path) -> None:
    pdf_path = tmp_path / "synthetic.pdf"
    pdf = fitz.open()
    page_one = pdf.new_page(width=300, height=300)
    page_one.insert_text((72, 72), "Synthetic PDF page one")
    page_two = pdf.new_page(width=300, height=300)
    page_two.insert_text((72, 72), "Synthetic PDF page two")
    pdf.save(pdf_path)
    pdf.close()

    database = Database(tmp_path / "test.db")
    database.initialize()
    case = database.create_case("PDF Case", "Synthetic")
    service = DocumentService(database, tmp_path / "documents", 1024 * 1024)
    document = service.upload(case.id, "synthetic.pdf", pdf_path.read_bytes())

    records = DocumentExtractor(database).extract_and_store(document.id)

    assert [record.page_number for record in records] == [1, 2]
    assert "page one" in records[0].text_content.lower()
    assert "page two" in records[1].text_content.lower()


def test_empty_pdf_page_is_recorded_without_text(tmp_path: Path) -> None:
    pdf_path = tmp_path / "empty-page.pdf"
    pdf = fitz.open()
    pdf.new_page(width=300, height=300)
    pdf.save(pdf_path)
    pdf.close()

    database = Database(tmp_path / "test.db")
    database.initialize()
    case = database.create_case("Empty PDF", "Synthetic")
    service = DocumentService(database, tmp_path / "documents", 1024 * 1024)
    document = service.upload(case.id, "empty-page.pdf", pdf_path.read_bytes())

    with pytest.raises(ExtractionError, match="No text could be extracted"):
        DocumentExtractor(database).extract_and_store(document.id)


def test_scanned_pdf_is_identified_as_requiring_ocr(tmp_path: Path) -> None:
    pdf_path = tmp_path / "scanned.pdf"
    pdf = fitz.open()
    page = pdf.new_page(width=300, height=300)
    pixmap = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 120, 120), 0)
    pixmap.set_rect(pixmap.irect, (32, 64, 96))
    page.insert_image(page.rect, pixmap=pixmap)
    pdf.save(pdf_path)
    pdf.close()

    database = Database(tmp_path / "test.db")
    database.initialize()
    case = database.create_case("Scanned PDF", "Synthetic")
    service = DocumentService(database, tmp_path / "documents", 1024 * 1024)
    document = service.upload(case.id, "scanned.pdf", pdf_path.read_bytes())

    records = DocumentExtractor(database).extract_and_store(document.id)
    refreshed = database.get_document(document.id)

    assert refreshed.extraction_status == "needs_ocr"
    assert len(records) == 1
    assert records[0].page_number == 1
    assert records[0].requires_ocr is True
    assert "OCR required" in records[0].source_label


def test_mixed_pdf_marks_partial_ocr_pages(tmp_path: Path) -> None:
    pdf_path = tmp_path / "mixed.pdf"
    pdf = fitz.open()
    text_page = pdf.new_page(width=300, height=300)
    text_page.insert_text((72, 72), "Selectable text page")
    image_page = pdf.new_page(width=300, height=300)
    pixmap = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 80, 80), 0)
    pixmap.set_rect(pixmap.irect, (200, 100, 50))
    image_page.insert_image(image_page.rect, pixmap=pixmap)
    pdf.save(pdf_path)
    pdf.close()

    database = Database(tmp_path / "test.db")
    database.initialize()
    case = database.create_case("Mixed PDF", "Synthetic")
    service = DocumentService(database, tmp_path / "documents", 1024 * 1024)
    document = service.upload(case.id, "mixed.pdf", pdf_path.read_bytes())

    records = DocumentExtractor(database).extract_and_store(document.id)
    refreshed = database.get_document(document.id)

    assert refreshed.extraction_status == "partial"
    assert [record.page_number for record in records] == [1, 2]
    assert records[0].requires_ocr is False
    assert "Selectable text page" in records[0].text_content
    assert records[1].requires_ocr is True


def test_docx_paragraph_and_table_extraction(tmp_path: Path) -> None:
    docx_path = tmp_path / "synthetic.docx"
    doc = DocxDocument()
    doc.add_paragraph("Paragraph one")
    table = doc.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = "Heading A"
    table.rows[0].cells[1].text = "Heading B"
    doc.add_paragraph("Paragraph three")
    doc.save(docx_path)

    database = Database(tmp_path / "test.db")
    database.initialize()
    case = database.create_case("DOCX Case", "Synthetic")
    service = DocumentService(database, tmp_path / "documents", 1024 * 1024)
    document = service.upload(case.id, "synthetic.docx", docx_path.read_bytes())

    records = DocumentExtractor(database).extract_and_store(document.id)

    assert len(records) == 1
    assert records[0].page_number is None
    assert "no reliable page mapping" in records[0].source_label
    assert "Paragraph one" in records[0].text_content
    assert "Heading A" in records[0].text_content
    assert "Paragraph three" in records[0].text_content


def test_empty_txt_extraction_fails(tmp_path: Path) -> None:
    database = Database(tmp_path / "test.db")
    database.initialize()
    case = database.create_case("Empty TXT", "Synthetic")

    stored_dir = tmp_path / "documents" / f"case-{case.id}"
    stored_dir.mkdir(parents=True)
    stored_path = stored_dir / "empty.txt"
    stored_path.write_bytes(b"")

    from app.database import Document
    import uuid
    document = Document(
        id=str(uuid.uuid4()), case_id=case.id, original_filename="empty.txt",
        file_type="txt", file_size=0, storage_location=str(stored_path.resolve()),
        uploaded_at="2026-11-23T00:00:00+00:00", processing_status="stored",
        sha256="empty-test",
    )
    database.add_document(document)

    with pytest.raises(ExtractionError):
        DocumentExtractor(database).extract_and_store(document.id)


def test_extraction_status_persists_after_failure(tmp_path: Path) -> None:
    database = Database(tmp_path / "test.db")
    database.initialize()
    case = database.create_case("Bad TXT", "Synthetic")

    stored_dir = tmp_path / "documents" / f"case-{case.id}"
    stored_dir.mkdir(parents=True)
    stored_path = stored_dir / "bad.txt"
    stored_path.write_bytes(b"\xff\xfe")

    from app.database import Document
    import uuid
    document = Document(
        id=str(uuid.uuid4()), case_id=case.id, original_filename="bad.txt",
        file_type="txt", file_size=2, storage_location=str(stored_path.resolve()),
        uploaded_at="2026-11-23T00:00:00+00:00", processing_status="stored",
        sha256="bad-test",
    )
    database.add_document(document)

    with pytest.raises(ExtractionError):
        DocumentExtractor(database).extract_and_store(document.id)

    reopened = Database(tmp_path / "test.db")
    reopened.initialize()
    stored = reopened.get_document_by_hash(case.id, "bad-test")

    assert stored is not None
    assert stored.extraction_status == "failed"
    assert stored.extraction_error
