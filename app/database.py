from __future__ import annotations

import json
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
    opened_at: str = ""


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
    SCHEMA_VERSION = 6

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
                case_columns = {
                    str(row["name"])
                    for row in connection.execute("PRAGMA table_info(cases)").fetchall()
                }
                if "opened_at" not in case_columns:
                    connection.execute(
                        "ALTER TABLE cases ADD COLUMN opened_at TEXT NOT NULL DEFAULT ''"
                    )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS workspace_findings (
                        finding_id TEXT PRIMARY KEY,
                        case_id INTEGER NOT NULL,
                        section_id TEXT NOT NULL,
                        ai_description TEXT NOT NULL,
                        epistemic_status TEXT NOT NULL,
                        presentation_label TEXT NOT NULL,
                        is_documented_fact INTEGER NOT NULL DEFAULT 0,
                        origin_label TEXT NOT NULL DEFAULT '',
                        subcategory TEXT NOT NULL DEFAULT '',
                        issues_json TEXT NOT NULL DEFAULT '[]',
                        metadata_json TEXT NOT NULL DEFAULT '{}',
                        sort_order INTEGER NOT NULL DEFAULT 0,
                        FOREIGN KEY (case_id) REFERENCES cases(id) ON DELETE CASCADE
                    )
                    """
                )
                finding_columns = {
                    str(row["name"])
                    for row in connection.execute("PRAGMA table_info(workspace_findings)").fetchall()
                }
                for column_name, statement in (
                    ("explanation", "ALTER TABLE workspace_findings ADD COLUMN explanation TEXT NOT NULL DEFAULT ''"),
                    ("finding_type", "ALTER TABLE workspace_findings ADD COLUMN finding_type TEXT NOT NULL DEFAULT ''"),
                    ("review_state", "ALTER TABLE workspace_findings ADD COLUMN review_state TEXT NOT NULL DEFAULT 'new'"),
                    ("sides_json", "ALTER TABLE workspace_findings ADD COLUMN sides_json TEXT NOT NULL DEFAULT '[]'"),
                    (
                        "human_verification",
                        "ALTER TABLE workspace_findings ADD COLUMN human_verification TEXT NOT NULL DEFAULT ''",
                    ),
                ):
                    if column_name not in finding_columns:
                        connection.execute(statement)
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS workspace_finding_citations (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        finding_id TEXT NOT NULL,
                        case_id INTEGER NOT NULL,
                        document_id TEXT NOT NULL,
                        document_name TEXT NOT NULL,
                        page_number INTEGER,
                        quoted_passage TEXT NOT NULL DEFAULT '',
                        matched_passage TEXT NOT NULL DEFAULT '',
                        citation_key TEXT NOT NULL,
                        verification_status TEXT NOT NULL,
                        issues_json TEXT NOT NULL DEFAULT '[]',
                        storage_location TEXT NOT NULL DEFAULT '',
                        file_type TEXT NOT NULL DEFAULT '',
                        sort_order INTEGER NOT NULL DEFAULT 0,
                        FOREIGN KEY (finding_id) REFERENCES workspace_findings(finding_id) ON DELETE CASCADE,
                        FOREIGN KEY (case_id) REFERENCES cases(id) ON DELETE CASCADE
                    )
                    """
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS workspace_case_meta (
                        case_id INTEGER PRIMARY KEY,
                        unsupported_json TEXT NOT NULL DEFAULT '[]',
                        issues_json TEXT NOT NULL DEFAULT '[]',
                        source_function_ids_json TEXT NOT NULL DEFAULT '[]',
                        updated_at TEXT NOT NULL,
                        FOREIGN KEY (case_id) REFERENCES cases(id) ON DELETE CASCADE
                    )
                    """
                )
                connection.execute("CREATE INDEX IF NOT EXISTS idx_documents_case_id ON documents(case_id)")
                connection.execute("CREATE INDEX IF NOT EXISTS idx_extracted_text_document_id ON extracted_text(document_id)")
                connection.execute("CREATE INDEX IF NOT EXISTS idx_extracted_text_case_id ON extracted_text(case_id)")
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_workspace_findings_case_id ON workspace_findings(case_id)"
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_workspace_finding_citations_case_id ON workspace_finding_citations(case_id)"
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_workspace_finding_citations_finding_id ON workspace_finding_citations(finding_id)"
                )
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

    def mark_case_opened(self, case_id: int) -> str:
        """Record that this case was opened. Does not change the case's updated time."""
        self.get_case(case_id)
        timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.connect() as connection:
            cursor = connection.execute(
                "UPDATE cases SET opened_at = ? WHERE id = ?",
                (timestamp, case_id),
            )
            if cursor.rowcount == 0:
                raise LookupError(f"Case {case_id} does not exist")
        return timestamp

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

    def replace_workspace_findings(
        self,
        case_id: int,
        findings: list[dict],
        citations: list[dict],
        unsupported: list[str],
        issues: list[str],
        source_function_ids: list[str],
    ) -> None:
        """Replace all workspace findings for a case. Does not touch documents or extracted_text."""
        self.get_case(case_id)
        timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.connect() as connection:
            connection.execute("DELETE FROM workspace_finding_citations WHERE case_id = ?", (case_id,))
            connection.execute("DELETE FROM workspace_findings WHERE case_id = ?", (case_id,))
            for finding in findings:
                connection.execute(
                    """
                    INSERT INTO workspace_findings (
                        finding_id, case_id, section_id, ai_description, epistemic_status,
                        presentation_label, is_documented_fact, origin_label, subcategory,
                        issues_json, metadata_json, sort_order,
                        explanation, finding_type, review_state, sides_json, human_verification
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        finding["finding_id"],
                        case_id,
                        finding["section_id"],
                        finding["ai_description"],
                        finding["epistemic_status"],
                        finding["presentation_label"],
                        1 if finding.get("is_documented_fact") else 0,
                        finding.get("origin_label", ""),
                        finding.get("subcategory", ""),
                        json.dumps(list(finding.get("issues") or [])),
                        json.dumps(dict(finding.get("metadata") or {})),
                        int(finding.get("sort_order", 0)),
                        finding.get("explanation", ""),
                        finding.get("finding_type", ""),
                        finding.get("review_state") or "new",
                        finding.get("sides_json") or "[]",
                        finding.get("human_verification") or "",
                    ),
                )
            for citation in citations:
                connection.execute(
                    """
                    INSERT INTO workspace_finding_citations (
                        finding_id, case_id, document_id, document_name, page_number,
                        quoted_passage, matched_passage, citation_key, verification_status,
                        issues_json, storage_location, file_type, sort_order
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        citation["finding_id"],
                        case_id,
                        citation["document_id"],
                        citation["document_name"],
                        citation.get("page_number"),
                        citation.get("quoted_passage", ""),
                        citation.get("matched_passage", ""),
                        citation["citation_key"],
                        citation["verification_status"],
                        json.dumps(list(citation.get("issues") or [])),
                        citation.get("storage_location", ""),
                        citation.get("file_type", ""),
                        int(citation.get("sort_order", 0)),
                    ),
                )
            connection.execute(
                """
                INSERT INTO workspace_case_meta (
                    case_id, unsupported_json, issues_json, source_function_ids_json, updated_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(case_id) DO UPDATE SET
                    unsupported_json = excluded.unsupported_json,
                    issues_json = excluded.issues_json,
                    source_function_ids_json = excluded.source_function_ids_json,
                    updated_at = excluded.updated_at
                """,
                (
                    case_id,
                    json.dumps(list(unsupported)),
                    json.dumps(list(issues)),
                    json.dumps(list(source_function_ids)),
                    timestamp,
                ),
            )

    def set_finding_review(self, case_id: int, finding_id: str, state: str) -> bool:
        """Record whether this finding is still new, kept, or set aside."""
        self.get_case(case_id)
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE workspace_findings
                SET review_state = ?
                WHERE case_id = ? AND finding_id = ?
                """,
                (state, case_id, finding_id),
            )
            return cursor.rowcount == 1

    def set_finding_human_verification(self, case_id: int, finding_id: str, state: str) -> bool:
        """Record whether a person confirmed this finding or marked it inaccurate.

        Citation verification_status is left unchanged. This does not read documents
        or call the local model.
        """
        self.get_case(case_id)
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE workspace_findings
                SET human_verification = ?
                WHERE case_id = ? AND finding_id = ?
                """,
                (state, case_id, finding_id),
            )
            return cursor.rowcount == 1

    def clear_workspace_findings(self, case_id: int) -> None:
        """Remove workspace findings for a case. Does not touch documents or extracted_text."""
        self.get_case(case_id)
        with self.connect() as connection:
            connection.execute("DELETE FROM workspace_finding_citations WHERE case_id = ?", (case_id,))
            connection.execute("DELETE FROM workspace_findings WHERE case_id = ?", (case_id,))
            connection.execute("DELETE FROM workspace_case_meta WHERE case_id = ?", (case_id,))

    def load_workspace_findings(self, case_id: int) -> dict:
        """Load workspace findings and meta for a case. Returns empty structures when none saved."""
        self.get_case(case_id)
        with self.connect() as connection:
            finding_rows = connection.execute(
                """
                SELECT * FROM workspace_findings
                WHERE case_id = ?
                ORDER BY sort_order ASC, finding_id ASC
                """,
                (case_id,),
            ).fetchall()
            citation_rows = connection.execute(
                """
                SELECT * FROM workspace_finding_citations
                WHERE case_id = ?
                ORDER BY sort_order ASC, id ASC
                """,
                (case_id,),
            ).fetchall()
            meta_row = connection.execute(
                "SELECT * FROM workspace_case_meta WHERE case_id = ?",
                (case_id,),
            ).fetchone()

        findings = [
            {
                "finding_id": str(row["finding_id"]),
                "section_id": str(row["section_id"]),
                "ai_description": str(row["ai_description"]),
                "epistemic_status": str(row["epistemic_status"]),
                "presentation_label": str(row["presentation_label"]),
                "is_documented_fact": bool(row["is_documented_fact"]),
                "origin_label": str(row["origin_label"]),
                "subcategory": str(row["subcategory"]),
                "issues": json.loads(row["issues_json"] or "[]"),
                "metadata": json.loads(row["metadata_json"] or "{}"),
                "sort_order": int(row["sort_order"]),
                "explanation": str(row["explanation"]) if "explanation" in row.keys() else "",
                "finding_type": str(row["finding_type"]) if "finding_type" in row.keys() else "",
                "review_state": str(row["review_state"]) if "review_state" in row.keys() else "new",
                "sides_json": str(row["sides_json"]) if "sides_json" in row.keys() else "[]",
                "human_verification": (
                    str(row["human_verification"]) if "human_verification" in row.keys() else ""
                ),
            }
            for row in finding_rows
        ]
        citations = [
            {
                "finding_id": str(row["finding_id"]),
                "document_id": str(row["document_id"]),
                "document_name": str(row["document_name"]),
                "page_number": row["page_number"],
                "quoted_passage": str(row["quoted_passage"]),
                "matched_passage": str(row["matched_passage"]),
                "citation_key": str(row["citation_key"]),
                "verification_status": str(row["verification_status"]),
                "issues": json.loads(row["issues_json"] or "[]"),
                "storage_location": str(row["storage_location"]),
                "file_type": str(row["file_type"]),
                "sort_order": int(row["sort_order"]),
            }
            for row in citation_rows
        ]
        if meta_row is None:
            meta = {
                "unsupported": [],
                "issues": [],
                "source_function_ids": [],
                "updated_at": None,
            }
        else:
            meta = {
                "unsupported": json.loads(meta_row["unsupported_json"] or "[]"),
                "issues": json.loads(meta_row["issues_json"] or "[]"),
                "source_function_ids": json.loads(meta_row["source_function_ids_json"] or "[]"),
                "updated_at": str(meta_row["updated_at"]),
            }
        return {"findings": findings, "citations": citations, "meta": meta}

    def workspace_analysis_times(self) -> dict[int, str]:
        """Last save time for cases that already have an analysis. Empty when none exists."""
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT case_id, updated_at, source_function_ids_json FROM workspace_case_meta"
            ).fetchall()
        times: dict[int, str] = {}
        for row in rows:
            source_ids = json.loads(row["source_function_ids_json"] or "[]")
            if source_ids and row["updated_at"]:
                times[int(row["case_id"])] = str(row["updated_at"])
        return times

    @staticmethod
    def _case_from_row(row: sqlite3.Row) -> Case:
        return Case(
            id=int(row["id"]),
            name=str(row["name"]),
            description=str(row["description"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
            opened_at=str(row["opened_at"]) if "opened_at" in row.keys() else "",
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
