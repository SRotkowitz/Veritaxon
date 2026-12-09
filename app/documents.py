from __future__ import annotations

import hashlib
import io
import os
import stat
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from app.database import Database, Document


ALLOWED_EXTENSIONS = {".pdf": "pdf", ".docx": "docx", ".txt": "txt"}
MAX_DOCX_ENTRIES = 1000
MAX_DOCX_UNCOMPRESSED_BYTES = 64 * 1024 * 1024


class DocumentUploadError(Exception):
    pass


class InvalidDocumentError(DocumentUploadError):
    pass


class DuplicateDocumentError(DocumentUploadError):
    pass


class DocumentStorageError(DocumentUploadError):
    pass


def safe_display_filename(filename: str) -> str:
    base = Path(str(filename).replace("\\", "/")).name
    base = "".join(character for character in base if character.isprintable() and character not in "\r\n\t")
    base = base.strip().strip(".")
    return base[:255] or "unnamed"


def validate_document(filename: str, data: bytes, max_upload_bytes: int) -> tuple[str, str]:
    display_name = safe_display_filename(filename)
    suffix = Path(display_name).suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise InvalidDocumentError("Only PDF, DOCX, and TXT files are supported")
    if not data:
        raise InvalidDocumentError("The uploaded file is empty")
    if len(data) > max_upload_bytes:
        raise InvalidDocumentError("The uploaded file exceeds the configured size limit")

    if suffix == ".pdf":
        if not data.startswith(b"%PDF-"):
            raise InvalidDocumentError("The uploaded PDF content is invalid")
        if b"%%EOF" not in data[-1024:]:
            raise InvalidDocumentError("The uploaded PDF is incomplete or invalid")
        if b" obj" not in data:
            raise InvalidDocumentError("The uploaded PDF structure is invalid")
        if b"/Type" not in data or (b"xref" not in data and b"/XRef" not in data):
            raise InvalidDocumentError("The uploaded PDF structure is invalid")
    elif suffix == ".docx":
        if not zipfile.is_zipfile(io.BytesIO(data)):
            raise InvalidDocumentError("The uploaded DOCX archive is invalid")
        try:
            with zipfile.ZipFile(io.BytesIO(data), "r") as archive:
                infos = archive.infolist()
                if len(infos) > MAX_DOCX_ENTRIES:
                    raise InvalidDocumentError("The uploaded DOCX package contains too many entries")

                names = set()
                total_size = 0
                for info in infos:
                    normalized = info.filename.replace("\\", "/").lstrip("/")
                    if not normalized or normalized in names:
                        raise InvalidDocumentError("The uploaded DOCX package contains duplicate or invalid entries")
                    names.add(normalized)
                    if normalized.startswith("../") or "/../" in f"/{normalized}":
                        raise InvalidDocumentError("The uploaded DOCX package contains unsafe paths")
                    total_size += info.file_size
                    if total_size > MAX_DOCX_UNCOMPRESSED_BYTES:
                        raise InvalidDocumentError("The uploaded DOCX package expands beyond the allowed size")
                    if info.flag_bits & 0x1:
                        raise InvalidDocumentError("Encrypted DOCX packages are not supported")

                if "[Content_Types].xml" not in names:
                    raise InvalidDocumentError("The uploaded DOCX package is missing content metadata")
                if "word/document.xml" not in names:
                    raise InvalidDocumentError("The uploaded DOCX package is missing its document body")
                bad_member = archive.testzip()
                if bad_member:
                    raise InvalidDocumentError("The uploaded DOCX package has a corrupted entry")
                archive.read("[Content_Types].xml")
                archive.read("word/document.xml")
        except InvalidDocumentError:
            raise
        except (zipfile.BadZipFile, KeyError, RuntimeError, OSError) as exc:
            raise InvalidDocumentError("The uploaded DOCX package is invalid") from exc
    else:
        try:
            data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise InvalidDocumentError("The uploaded TXT file is not valid UTF-8 text") from exc

    return display_name, ALLOWED_EXTENSIONS[suffix]


class DocumentService:
    def __init__(self, database: Database, documents_dir: Path, max_upload_bytes: int) -> None:
        self.database = database
        self.documents_dir = documents_dir.absolute()
        self.max_upload_bytes = max_upload_bytes

    def _prepare_root(self) -> Path:
        root = self.documents_dir
        if root.is_symlink():
            raise DocumentStorageError("Document storage root is a symbolic link")
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(root, 0o700)
        if root.is_symlink():
            raise DocumentStorageError("Document storage root is a symbolic link")
        return root.resolve()

    def case_vault_path(self, case_id: int) -> Path:
        """Absolute path to the isolated document vault for a case."""
        return (self.documents_dir.absolute() / f"case-{case_id}").resolve()

    def ensure_case_vault(self, case_id: int) -> Path:
        """Create the per-case document vault if missing. Safe to call repeatedly."""
        case_dir, _pending = self._prepare_case_dir(case_id)
        return case_dir

    def _prepare_case_dir(self, case_id: int) -> tuple[Path, Path]:
        root = self._prepare_root()
        case_dir = root / f"case-{case_id}"
        if case_dir.is_symlink():
            raise DocumentStorageError("Case document directory is a symbolic link")
        case_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(case_dir, 0o700)
        if case_dir.is_symlink():
            raise DocumentStorageError("Case document directory is a symbolic link")
        case_resolved = case_dir.resolve()
        if not case_resolved.is_relative_to(root):
            raise DocumentStorageError("Case document directory escapes the storage root")

        pending_dir = root / ".pending"
        if pending_dir.is_symlink():
            raise DocumentStorageError("Pending document directory is a symbolic link")
        pending_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(pending_dir, 0o700)
        if not pending_dir.resolve().is_relative_to(root):
            raise DocumentStorageError("Pending document directory escapes the storage root")
        return case_resolved, pending_dir.resolve()

    def reconcile(self) -> None:
        root = self._prepare_root()
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT id, storage_location FROM documents"
            ).fetchall()
            referenced = {str(row["storage_location"]) for row in rows}

            for row in rows:
                storage_path = Path(str(row["storage_location"]))
                try:
                    resolved = storage_path.resolve()
                except (OSError, RuntimeError):
                    connection.execute("DELETE FROM documents WHERE id = ?", (str(row["id"]),))
                    continue
                if resolved.is_symlink() or not resolved.is_relative_to(root):
                    connection.execute("DELETE FROM documents WHERE id = ?", (str(row["id"]),))
                    continue
                if not resolved.is_file():
                    connection.execute("DELETE FROM documents WHERE id = ?", (str(row["id"]),))

        valid_paths = set()
        for location in referenced:
            path = Path(location)
            try:
                resolved = path.resolve()
                if resolved.is_relative_to(root) and resolved.is_file():
                    valid_paths.add(str(resolved))
            except (OSError, RuntimeError):
                continue

        pending_dir = root / ".pending"
        if pending_dir.exists() and not pending_dir.is_symlink():
            for staged in pending_dir.iterdir():
                if staged.is_symlink() or staged.is_file():
                    try:
                        staged.unlink()
                    except OSError:
                        pass

        for case_dir in root.iterdir():
            if not case_dir.is_dir() or case_dir.is_symlink() or case_dir.name.startswith("."):
                continue
            for stored in case_dir.iterdir():
                if stored.is_symlink():
                    try:
                        stored.unlink()
                    except OSError:
                        pass
                elif stored.is_file() and str(stored.resolve()) not in valid_paths:
                    try:
                        stored.unlink()
                    except OSError:
                        pass

    def upload(self, case_id: int, filename: str, data: bytes) -> Document:
        try:
            self.database.get_case(case_id)
        except LookupError as exc:
            raise LookupError(f"Case {case_id} does not exist") from exc

        display_name, file_type = validate_document(filename, data, self.max_upload_bytes)
        digest = hashlib.sha256(data).hexdigest()

        existing = self.database.get_document_by_hash(case_id, digest)
        if existing:
            raise DuplicateDocumentError("This document has already been uploaded to this case")

        try:
            case_dir, pending_dir = self._prepare_case_dir(case_id)
        except DocumentStorageError:
            raise
        except OSError as exc:
            raise DocumentStorageError("The document could not be stored locally") from exc

        timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        document_id = str(uuid.uuid4())
        suffix = Path(display_name).suffix.lower()
        staged_path = pending_dir / f"{document_id}{suffix}.part"
        final_path = (case_dir / f"{document_id}{suffix}").resolve()

        if not final_path.is_relative_to(case_dir) or not case_dir.is_relative_to(self.documents_dir.resolve()):
            raise DocumentStorageError("Document storage path escapes the permitted directory")

        try:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            descriptor = os.open(staged_path, flags, 0o600)
            with os.fdopen(descriptor, "wb") as staged:
                staged.write(data)
                staged.flush()
                os.fsync(staged.fileno())
            os.chmod(staged_path, 0o600)
        except OSError as exc:
            try:
                staged_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise DocumentStorageError("The document could not be staged locally") from exc

        document = Document(
            id=document_id,
            case_id=case_id,
            original_filename=display_name,
            file_type=file_type,
            file_size=len(data),
            storage_location=str(final_path),
            uploaded_at=timestamp,
            processing_status="stored",
            sha256=digest,
        )

        try:
            self.database.add_document(document)
        except Exception:
            try:
                staged_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise

        try:
            os.replace(staged_path, final_path)
            os.chmod(final_path, 0o600)
            directory_flags = getattr(os, "O_DIRECTORY", 0)
            if directory_flags:
                directory_fd = os.open(case_dir, os.O_RDONLY | directory_flags)
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
        except OSError as exc:
            self.database.delete_document(document_id)
            try:
                staged_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise DocumentStorageError("The document could not be finalized locally") from exc

        return document

    def delete_case(self, case_id: int) -> DeleteCaseResult:
        self.database.get_case(case_id)
        documents = self.database.list_documents(case_id)

        root = self._prepare_root()
        deleted_file_count = 0
        failed_file_count = 0
        for document in documents:
            try:
                path = Path(document.storage_location).resolve()
                if not path.is_relative_to(root):
                    failed_file_count += 1
                    continue
                if path.is_symlink():
                    failed_file_count += 1
                    continue
                if path.is_file():
                    path.unlink()
                    deleted_file_count += 1
            except (OSError, RuntimeError):
                failed_file_count += 1

        if failed_file_count:
            try:
                self.reconcile()
            except Exception:
                pass
            return DeleteCaseResult(False, deleted_file_count, failed_file_count)

        try:
            self.database.delete_case(case_id)
        except Exception:
            try:
                self.reconcile()
            except Exception:
                pass
            return DeleteCaseResult(False, deleted_file_count, len(documents))

        # Remove the empty per-case vault directory when possible.
        try:
            case_dir = (root / f"case-{case_id}").resolve()
            if case_dir.is_relative_to(root) and case_dir.is_dir() and not case_dir.is_symlink():
                remaining = list(case_dir.iterdir())
                if not remaining:
                    case_dir.rmdir()
        except OSError:
            pass

        return DeleteCaseResult(True, deleted_file_count, 0)

    def list_documents(self, case_id: int) -> list[Document]:
        try:
            return self.database.list_documents(case_id)
        except LookupError:
            raise LookupError(f"Case {case_id} does not exist")

    def delete_document(self, document_id: str) -> None:
        try:
            document = self.database.get_document(document_id)
        except LookupError as exc:
            raise LookupError(f"Document {document_id} does not exist") from exc

        root = self._prepare_root()
        path_error: Exception | None = None
        try:
            path = Path(document.storage_location).resolve()
            if path.is_symlink() or not path.is_relative_to(root):
                raise DocumentStorageError("Document storage path escapes the permitted directory")
            if path.is_file():
                path.unlink()
        except DocumentStorageError:
            raise
        except (OSError, RuntimeError) as exc:
            path_error = exc

        try:
            self.database.delete_document(document_id)
        except LookupError:
            raise
        except Exception:
            try:
                self.reconcile()
            except Exception:
                pass
            raise DocumentStorageError("The document metadata could not be removed") from path_error

        if path_error is not None:
            try:
                self.reconcile()
            except Exception:
                pass
            raise DocumentStorageError("The document file could not be removed locally") from path_error


@dataclass(frozen=True)
class DeleteCaseResult:
    success: bool
    deleted_file_count: int
    failed_file_count: int
