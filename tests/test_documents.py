from pathlib import Path

import pytest
import sqlite3

from app.database import Database
from app.documents import (
    DocumentService,
    DocumentStorageError,
    DuplicateDocumentError,
    InvalidDocumentError,
)


def create_service(tmp_path: Path) -> tuple[Database, DocumentService]:
    database = Database(tmp_path / "test.db")
    database.initialize()
    service = DocumentService(database, tmp_path / "documents", 1024 * 1024)
    return database, service


def test_upload_records_metadata_and_persists(tmp_path: Path) -> None:
    database, service = create_service(tmp_path)
    case = database.create_case("Upload Case", "Synthetic")

    document = service.upload(case.id, "../evidence.txt", b"Synthetic evidence\n")

    assert document.original_filename == "evidence.txt"
    assert document.file_type == "txt"
    assert document.file_size == len(b"Synthetic evidence\n")
    assert document.processing_status == "stored"
    assert Path(document.storage_location).is_file()
    assert database.list_documents(case.id)[0].id == document.id


def test_duplicate_upload_is_rejected_without_overwriting(tmp_path: Path) -> None:
    database, service = create_service(tmp_path)
    case = database.create_case("Duplicate Case", "Synthetic")

    first = service.upload(case.id, "memo.txt", b"Same content\n")

    with pytest.raises(DuplicateDocumentError):
        service.upload(case.id, "other-name.txt", b"Same content\n")

    assert len(service.list_documents(case.id)) == 1
    assert Path(first.storage_location).read_bytes() == b"Same content\n"


def test_invalid_extension_is_rejected(tmp_path: Path) -> None:
    database, service = create_service(tmp_path)
    case = database.create_case("Invalid Case", "Synthetic")

    with pytest.raises(InvalidDocumentError, match="PDF, DOCX, and TXT"):
        service.upload(case.id, "malware.exe", b"not allowed")


def test_invalid_pdf_content_is_rejected(tmp_path: Path) -> None:
    database, service = create_service(tmp_path)
    case = database.create_case("PDF Case", "Synthetic")

    with pytest.raises(InvalidDocumentError, match="PDF"):
        service.upload(case.id, "fake.pdf", b"not a pdf")


def test_upload_size_limit_is_enforced(tmp_path: Path) -> None:
    database = Database(tmp_path / "test.db")
    database.initialize()
    service = DocumentService(database, tmp_path / "documents", 8)
    case = database.create_case("Size Case", "Synthetic")

    with pytest.raises(InvalidDocumentError, match="size limit"):
        service.upload(case.id, "large.txt", b"123456789")


def test_missing_case_is_rejected(tmp_path: Path) -> None:
    database, service = create_service(tmp_path)

    with pytest.raises(LookupError, match="Case 999"):
        service.upload(999, "memo.txt", b"Synthetic")


def test_storage_error_is_reported(tmp_path: Path) -> None:
    database, service = create_service(tmp_path)
    case = database.create_case("Storage Case", "Synthetic")

    blocked = tmp_path / "documents"
    blocked.write_text("blocks directory creation")
    service.documents_dir = blocked

    with pytest.raises(DocumentStorageError):
        service.upload(case.id, "memo.txt", b"Synthetic")


def test_documents_persist_after_database_reopen(tmp_path: Path) -> None:
    database_path = tmp_path / "test.db"
    database = Database(database_path)
    database.initialize()
    case = database.create_case("Persistence Case", "Synthetic")
    service = DocumentService(database, tmp_path / "documents", 1024 * 1024)

    document = service.upload(case.id, "memo.txt", b"Persistent")

    reopened = Database(database_path)
    reopened.initialize()

    assert reopened.list_documents(case.id)[0].id == document.id


def test_schema_version_and_foreign_key(tmp_path: Path) -> None:
    database = Database(tmp_path / "test.db")
    database.initialize()

    assert database.get_schema_version() == Database.SCHEMA_VERSION

    with database.connect() as connection:
        foreign_keys = connection.execute("PRAGMA foreign_key_list(documents)").fetchall()

    assert foreign_keys
    assert foreign_keys[0]["table"] == "cases"


def test_reconcile_removes_metadata_for_missing_file(tmp_path: Path) -> None:
    database, service = create_service(tmp_path)
    case = database.create_case("Crash Case", "Synthetic")
    document = service.upload(case.id, "before-crash.txt", b"body")
    Path(document.storage_location).unlink()

    service.reconcile()

    assert database.list_documents(case.id) == []


def test_reconcile_removes_staged_and_unreferenced_files(tmp_path: Path) -> None:
    database, service = create_service(tmp_path)
    root = service.documents_dir
    case_dir = root / "case-999"
    pending = root / ".pending"
    case_dir.mkdir(parents=True)
    pending.mkdir(parents=True)
    staged = pending / "staged.part"
    orphan = case_dir / "orphan.txt"
    staged.write_bytes(b"partial")
    orphan.write_bytes(b"orphan")

    service.reconcile()

    assert not staged.exists()
    assert not orphan.exists()


def test_database_insert_failure_removes_staged_file(tmp_path: Path) -> None:
    database, service = create_service(tmp_path)
    case = database.create_case("DB Failure", "Synthetic")

    def fail_insert(document):
        raise sqlite3.OperationalError("simulated database failure")

    database.add_document = fail_insert

    with pytest.raises(sqlite3.OperationalError):
        service.upload(case.id, "memo.txt", b"Synthetic")

    assert not list(service.documents_dir.rglob("*.part"))


def test_symlink_document_root_is_rejected(tmp_path: Path) -> None:
    database, service = create_service(tmp_path)
    case = database.create_case("Symlink Case", "Synthetic")
    target = tmp_path / "target"
    target.mkdir()
    symlink = tmp_path / "symlink-documents"
    symlink.symlink_to(target, target_is_directory=True)

    symlink_service = DocumentService(database, symlink, 1024 * 1024)

    with pytest.raises(DocumentStorageError):
        symlink_service.upload(case.id, "memo.txt", b"Synthetic")


def test_corrupt_docx_package_is_rejected(tmp_path: Path) -> None:
    database, service = create_service(tmp_path)
    case = database.create_case("Corrupt DOCX", "Synthetic")
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types></Types>")
        archive.writestr("other.txt", "not a Word document")

    with pytest.raises(InvalidDocumentError):
        service.upload(case.id, "fake.docx", buffer.getvalue())


def test_corrupt_pdf_is_rejected(tmp_path: Path) -> None:
    database, service = create_service(tmp_path)
    case = database.create_case("Corrupt PDF", "Synthetic")

    with pytest.raises(InvalidDocumentError):
        service.upload(case.id, "fake.pdf", b"%PDF-1.7\n1 0 obj\n%%EOF")


def test_case_deletion_removes_metadata_and_physical_files(tmp_path: Path) -> None:
    database, service = create_service(tmp_path)
    case = database.create_case("Delete Case", "Synthetic")
    document = service.upload(case.id, "memo.txt", b"Synthetic")

    service.delete_case(case.id)

    assert not Path(document.storage_location).exists()
    with database.connect() as connection:
        count = connection.execute("SELECT COUNT(*) FROM documents WHERE case_id=?", (case.id,)).fetchone()[0]
    assert count == 0


def test_duplicate_across_cases_is_allowed(tmp_path: Path) -> None:
    database, service = create_service(tmp_path)
    case_a = database.create_case("Case A", "Synthetic")
    case_b = database.create_case("Case B", "Synthetic")

    document_a = service.upload(case_a.id, "memo.txt", b"Same")
    document_b = service.upload(case_b.id, "renamed.txt", b"Same")

    assert document_a.storage_location != document_b.storage_location
    assert f"case-{case_a.id}" in document_a.storage_location
    assert f"case-{case_b.id}" in document_b.storage_location


def test_ensure_case_vault_creates_isolated_directory(tmp_path: Path) -> None:
    database, service = create_service(tmp_path)
    case = database.create_case("Vault Case", "Synthetic")

    vault = service.ensure_case_vault(case.id)

    assert vault.is_dir()
    assert vault.name == f"case-{case.id}"
    assert vault == service.case_vault_path(case.id)
    # Second call is idempotent
    assert service.ensure_case_vault(case.id) == vault


def test_delete_document_removes_file_and_metadata(tmp_path: Path) -> None:
    database, service = create_service(tmp_path)
    case = database.create_case("Remove Document", "Synthetic")
    document = service.upload(case.id, "memo.txt", b"Synthetic evidence\n")
    storage_path = Path(document.storage_location)

    service.delete_document(document.id)

    assert not storage_path.exists()
    assert database.list_documents(case.id) == []
    with pytest.raises(LookupError):
        database.get_document(document.id)


def test_delete_missing_document_raises(tmp_path: Path) -> None:
    database, service = create_service(tmp_path)

    with pytest.raises(LookupError, match="does not exist"):
        service.delete_document("missing-document-id")
