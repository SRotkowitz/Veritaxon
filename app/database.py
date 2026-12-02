from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


@dataclass(frozen=True)
class Case:
    id: int
    name: str
    description: str
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class Document:
    id: str
    case_id: int
    original_filename: str
    file_type: str
    file_size: int
    storage_location: str
    uploaded_at: str
    processing_status: str
    sha256: str
    extraction_status: str = "pending"
    extraction_error: str = ""
    extracted_at: str | None = None


@dataclass(frozen=True)
class ExtractedText:
    id: int
    document_id: str
    case_id: int
    page_number: int | None
    source_label: str
    text_content: str
    extracted_at: str
    requires_ocr: bool = False


class Database:
    SCHEMA_VERSION = 5

    def __init__(self, database_path: Path) -> None:
        self.database_path = database_path.resolve()
        self.database_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            self.database_path.parent.chmod(0o700)
        except OSError:
            pass
        if self.database_path.exists():
            try:
                self.database_path.chmod(0o600)
            except OSError:
                pass

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        if self.database_path.exists():
            try:
                self.database_path.chmod(0o600)
            except OSError:
                pass
        return connection

    def initialize(self) -> None:
        with self.connect() as connection:
            metadata_table = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_metadata'"
            ).fetchone()

            current_version = 0
            if metadata_table:
                row = connection.execute(
                    "SELECT schema_version FROM schema_metadata WHERE id = 1"
                ).fetchone()
                current_version = int(row["schema_version"]) if row else 0
            else:
                cases_table = connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='cases'"
                ).fetchone()
                documents_table = connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='documents'"
                ).fetchone()
                if cases_table and not documents_table:
                    current_version = 1

            if current_version > self.SCHEMA_VERSION:
                raise RuntimeError(
                    f"Unsupported database schema version {current_version}; "
                    f"maximum supported version is {self.SCHEMA_VERSION}"
                )

            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute("CREATE TABLE IF NOT EXISTS schema_metadata (id INTEGER PRIMARY KEY CHECK (id = 1), schema_version INTEGER NOT NULL)")
                connection.execute("CREATE TABLE IF NOT EXISTS cases (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL)")
                connection.execute("CREATE TABLE IF NOT EXISTS documents (id TEXT PRIMARY KEY, case_id INTEGER NOT NULL, original_filename TEXT NOT NULL, file_type TEXT NOT NULL, file_size INTEGER NOT NULL CHECK (file_size >= 0), storage_location TEXT NOT NULL, uploaded_at TEXT NOT NULL, processing_status TEXT NOT NULL, sha256 TEXT NOT NULL, extraction_status TEXT NOT NULL DEFAULT 'pending', extraction_error TEXT NOT NULL DEFAULT '', extracted_at TEXT, FOREIGN KEY (case_id) REFERENCES cases(id) ON DELETE CASCADE, UNIQUE(case_id, sha256))")
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS extracted_text (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        document_id TEXT NOT NULL,
                        case_id INTEGER NOT NULL,
                        page_number INTEGER,
                        source_label TEXT NOT NULL,
                        text_content TEXT NOT NULL DEFAULT '',
                        extracted_at TEXT NOT NULL,
                        requires_ocr INTEGER NOT NULL DEFAULT 0,
                        FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE,
                        FOREIGN KEY (case_id) REFERENCES cases(id) ON DELETE CASCADE
                    )
                    """
                )
                extracted_columns = {
                    str(row["name"])
                    for row in connection.execute("PRAGMA table_info(extracted_text)").fetchall()
                }
                if "requires_ocr" not in extracted_columns:
                    connection.execute(
                        "ALTER TABLE extracted_text ADD COLUMN requires_ocr INTEGER NOT NULL DEFAULT 0"
                    )
                connection.execute("CREATE INDEX IF NOT EXISTS idx_documents_case_id ON documents(case_id)")
                connection.execute("CREATE INDEX IF NOT EXISTS idx_extracted_text_document_id ON extracted_text(document_id)")
                connection.execute("CREATE INDEX IF NOT EXISTS idx_extracted_text_case_id ON extracted_text(case_id)")
                connection.execute(
                    """
                    INSERT INTO schema_metadata (id, schema_version)
                    VALUES (1, ?)
                    ON CONFLICT(id) DO UPDATE SET schema_version = excluded.schema_version
                    """,
                    (self.SCHEMA_VERSION,),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    def get_schema_version(self) -> int:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT schema_version FROM schema_metadata WHERE id = 1"
            ).fetchone()
        return int(row["schema_version"] if row else 0)

    def create_case(self, name: str, description: str = "") -> Case:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Case name is required")
        timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.connect() as connection:
            cursor = connection.execute(
                "INSERT INTO cases (name, description, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (clean_name, description.strip(), timestamp, timestamp),
            )
            case_id = cursor.lastrowid
        return self.get_case(case_id)

    def get_case(self, case_id: int) -> Case:
        with self.connect() as connection:
            row = connection.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
        if row is None:
            raise LookupError(f"Case {case_id} does not exist")
        return self._case_from_row(row)

    def list_cases(self) -> list[Case]:
        with self.connect() as connection:
            rows = connection.execute("SELECT * FROM cases ORDER BY updated_at DESC, id DESC").fetchall()
        return [self._case_from_row(row) for row in rows]

    def update_case(self, case_id: int, name: str, description: str) -> Case:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Case name is required")
        timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.connect() as connection:
            cursor = connection.execute(
                "UPDATE cases SET name = ?, description = ?, updated_at = ? WHERE id = ?",
                (clean_name, description.strip(), timestamp, case_id),
            )
            if cursor.rowcount == 0:
                raise LookupError(f"Case {case_id} does not exist")
        return self.get_case(case_id)

    def add_document(self, document: Document) -> Document:
        try:
            self.get_case(document.case_id)
        except LookupError:
            raise LookupError(f"Case {document.case_id} does not exist")
        with self.connect() as connection:
            try:
                connection.execute(
                    """
                    INSERT INTO documents (
                        id, case_id, original_filename, file_type, file_size,
                        storage_location, uploaded_at, processing_status, sha256,
                        extraction_status, extraction_error, extracted_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        document.id,
                        document.case_id,
                        document.original_filename,
                        document.file_type,
                        document.file_size,
                        document.storage_location,
                        document.uploaded_at,
                        document.processing_status,
                        document.sha256,
                        document.extraction_status,
                        document.extraction_error,
                        document.extracted_at,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError("Duplicate document for this case") from exc
        return document

    def get_document_by_hash(self, case_id: int, sha256: str) -> Document | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM documents WHERE case_id = ? AND sha256 = ?",
                (case_id, sha256),
            ).fetchone()
        return self._document_from_row(row) if row else None

    def get_document(self, document_id: str) -> Document:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM documents WHERE id = ?",
                (document_id,),
            ).fetchone()
        if row is None:
            raise LookupError(f"Document {document_id} does not exist")
        return self._document_from_row(row)

    def list_documents(self, case_id: int) -> list[Document]:
        self.get_case(case_id)
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM documents WHERE case_id = ? ORDER BY uploaded_at DESC, id DESC",
                (case_id,),
            ).fetchall()
        return [self._document_from_row(row) for row in rows]

    def delete_document(self, document_id: str) -> None:
        with self.connect() as connection:
            cursor = connection.execute("DELETE FROM documents WHERE id = ?", (document_id,))
            if cursor.rowcount == 0:
                raise LookupError(f"Document {document_id} does not exist")

    def delete_case(self, case_id: int) -> None:
        with self.connect() as connection:
            cursor = connection.execute("DELETE FROM cases WHERE id = ?", (case_id,))
            if cursor.rowcount == 0:
                raise LookupError(f"Case {case_id} does not exist")

    def replace_extracted_text(
        self,
        document_id: str,
        case_id: int,
        records: list[tuple[int | None, str, str, bool]],
        status: str,
        error: str = "",
    ) -> None:
        timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.connect() as connection:
            connection.execute(
                "DELETE FROM extracted_text WHERE document_id = ?",
                (document_id,),
            )
            for page_number, source_label, text_content, requires_ocr in records:
                connection.execute(
                    """
                    INSERT INTO extracted_text
                        (document_id, case_id, page_number, source_label, text_content, extracted_at, requires_ocr)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        document_id,
                        case_id,
                        page_number,
                        source_label,
                        text_content,
                        timestamp,
                        1 if requires_ocr else 0,
                    ),
                )
            connection.execute(
                """
                UPDATE documents
                SET extraction_status = ?, extraction_error = ?, extracted_at = ?
                WHERE id = ?
                """,
                (status, error[:1000], timestamp, document_id),
            )

    def list_extracted_text(self, document_id: str) -> list[ExtractedText]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM extracted_text WHERE document_id = ? ORDER BY COALESCE(page_number, id), id",
                (document_id,),
            ).fetchall()
        return [
            ExtractedText(
                id=int(row["id"]),
                document_id=str(row["document_id"]),
                case_id=int(row["case_id"]),
                page_number=row["page_number"],
                source_label=str(row["source_label"]),
                text_content=str(row["text_content"]),
                extracted_at=str(row["extracted_at"]),
                requires_ocr=bool(row["requires_ocr"]),
            )
            for row in rows
        ]

    @staticmethod
    def _case_from_row(row: sqlite3.Row) -> Case:
        return Case(
            id=int(row["id"]),
            name=str(row["name"]),
            description=str(row["description"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    @staticmethod
    def _document_from_row(row: sqlite3.Row) -> Document:
        return Document(
            id=str(row["id"]),
            case_id=int(row["case_id"]),
            original_filename=str(row["original_filename"]),
            file_type=str(row["file_type"]),
            file_size=int(row["file_size"]),
            storage_location=str(row["storage_location"]),
            uploaded_at=str(row["uploaded_at"]),
            processing_status=str(row["processing_status"]),
            sha256=str(row["sha256"]),
            extraction_status=str(row["extraction_status"]),
            extraction_error=str(row["extraction_error"]),
            extracted_at=str(row["extracted_at"]) if row["extracted_at"] is not None else None,
        )
