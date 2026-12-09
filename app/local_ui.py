"""Local case and file screen.

Lists cases and the selected case's files. Import, case rename, and delete
call the existing database and document functions. Analyze runs the existing
facts, timeline, contradictions, and gaps pass and saves the workspace.
The source reader opens from a file row or a citation.
Ask uses the existing case chat for the open case.
Streamlit stays in place.

Run:
    PYTHONPATH=. .venv/bin/python -m app.local_ui

Binds to 127.0.0.1 only. Default port is 8765 (VERITAXON_DESK_PORT).
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from app.ai_service import (
    OllamaError,
    OllamaService,
    OllamaTimeoutError,
    build_evidence_prompt,
    choose_default_model,
)
from app.analysis import ANALYSIS_FUNCTIONS, build_analysis_prompt, validate_analysis_response
from app.organize import REVIEW_SECTIONS, apply_rank_marks, rank_section
from app.case_chat import append_exchange, clear_chat, load_chat, save_chat
from app.citations import (
    build_evidence_units,
    citation_link_label,
    evidence_batches,
    format_evidence_context,
    pdf_page_count,
    render_pdf_page_image,
    verify_analysis,
)
from app.config import Settings, ensure_local_directories
from app.database import Database, Document
from app.documents import (
    DocumentService,
    DocumentStorageError,
    DuplicateDocumentError,
    InvalidDocumentError,
)
from app.extraction import DocumentExtractor, ExtractionError
from app.logging_config import configure_logging
from app.workspace import (
    cited_finding_contexts,
    empty_workspace,
    format_findings_context,
    load_case_workspace,
    merge_analysis_result,
    ordered_section_items,
    save_case_workspace,
    workspace_section_summary,
)

logger = logging.getLogger("veritaxon.desk")

_CASE_FILES = re.compile(r"^/api/cases/([1-9]\d{0,17})/files$")
_CASE_BRIEF = re.compile(r"^/api/cases/([1-9]\d{0,17})/brief$")
_CASE_ANALYZE = re.compile(r"^/api/cases/([1-9]\d{0,17})/analyze$")
_CASE_ORGANIZE = re.compile(r"^/api/cases/([1-9]\d{0,17})/organize$")
_CASE_ACTIVITY = re.compile(r"^/api/cases/([1-9]\d{0,17})/activity$")
_CASE_ASK = re.compile(r"^/api/cases/([1-9]\d{0,17})/ask$")
_CASE_EVIDENCE = re.compile(r"^/api/cases/([1-9]\d{0,17})/evidence$")
_CASE_OPENED = re.compile(r"^/api/cases/([1-9]\d{0,17})/opened$")
_CASE_REVIEW = re.compile(
    r"^/api/cases/([1-9]\d{0,17})/findings/([A-Za-z0-9_-]{1,80})/review$"
)
_CASE_CHECK = re.compile(
    r"^/api/cases/([1-9]\d{0,17})/findings/([A-Za-z0-9_-]{1,80})/check$"
)
_REVIEW_STATES = {"new", "kept", "set_aside"}
_CHECK_STATES = {"", "confirmed", "inaccurate"}
_CASE_ONE = re.compile(r"^/api/cases/([1-9]\d{0,17})$")
_FILE_UUID = (
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
_FILE_ONE = re.compile(rf"^/api/files/({_FILE_UUID})$")
_FILE_SOURCE = re.compile(rf"^/api/files/({_FILE_UUID})/source$")
_FILE_PAGE = re.compile(rf"^/api/files/({_FILE_UUID})/page$")
_JSON_LIMIT = 64 * 1024
_UPLOAD_OVERHEAD = 16 * 1024


def _page_bytes() -> bytes:
    return Path(__file__).with_name("local_ui.html").read_text(encoding="utf-8").encode("utf-8")


class DeskError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


BRIEF_SECTIONS = (
    ("facts", "Facts"),
    ("timeline", "Timeline"),
    ("contradictions", "Contradictions"),
    ("gaps", "Gaps"),
)
FULL_ANALYSIS = ("identify", "timeline", "contradictions", "gaps")


def activity_percent(activity: dict) -> int:
    """Completion across the known steps. The current step fills as text arrives."""
    if activity.get("phase") == "saving":
        return 100
    try:
        total = int(activity.get("total") or 1)
    except (TypeError, ValueError):
        total = 1
    if total < 1:
        total = 1
    try:
        index = int(activity.get("index") or 1)
    except (TypeError, ValueError):
        index = 1
    index = min(max(index, 1), total)
    try:
        received = int(activity.get("received") or 0)
    except (TypeError, ValueError):
        received = 0
    if received < 0:
        received = 0
    phase = activity.get("phase") or "writing"
    if phase == "checking":
        within = 0.92
    elif phase == "starting":
        within = 0.04
    else:
        within = min(0.9, 0.08 + received / 1800)
    percent = round(((index - 1) + within) / total * 100)
    return max(1, min(99, percent))


def brief_status_word(finding) -> str:
    """One status word for a brief row."""
    label = finding.presentation_label or ""
    if label.startswith("Unverified"):
        return "unverified"
    if finding.is_documented_fact or label == "Documented fact":
        return "documented"
    if finding.epistemic_status == "inference" or label.startswith("Inference"):
        return "inference"
    if finding.epistemic_status == "uncertainty" or "Uncertainty" in label:
        return "uncertainty"
    return "unverified"


def brief_source_name(finding) -> str:
    verified = [
        citation.document_name.strip()
        for citation in finding.citations
        if citation.is_verified and citation.document_name.strip()
    ]
    if verified:
        return verified[0]
    for citation in finding.citations:
        name = citation.document_name.strip()
        if name:
            return name
    return ""


def evidence_citation_record(citation, index: int) -> dict:
    """One stored citation for Evidence, including a quote the check did not accept.

    `verified` is the citation check. It is separate from a person's later
    confirmed or inaccurate decision on the finding.
    """
    document_id = str(getattr(citation, "document_id", "") or "").strip()
    if document_id in {"[missing]", "[unverified]"}:
        document_id = ""
    name = str(getattr(citation, "document_name", "") or "").strip()
    if name in {"[missing]", "[unverified]"}:
        name = ""
    page = getattr(citation, "page_number", None)
    if isinstance(page, bool) or not isinstance(page, int):
        page = None
    matched = str(getattr(citation, "matched_passage", "") or "").strip()
    quoted = str(getattr(citation, "quoted_passage", "") or "").strip()
    status = str(getattr(citation, "verification_status", "") or "")
    verified = status in {"verified", "verified_with_warnings"} and bool(matched) and bool(document_id)
    issues = [
        str(item)
        for item in (getattr(citation, "issues", ()) or ())
        if str(item).strip()
    ]
    return {
        "index": index,
        "source": name,
        "document_id": document_id,
        "page": page,
        "passage": matched if verified else "",
        "quoted_passage": quoted,
        "verified": verified,
        "verification_status": status,
        "issues": issues,
    }


def evidence_side_records(finding, records: list[dict]) -> list[dict]:
    """Side claims, with each side's citations in the same order they were stored."""
    if not finding.sides:
        return []
    cursor = 0
    sides = []
    for side in finding.sides:
        count = len(side.citations)
        if count and cursor + count <= len(records):
            chosen = records[cursor : cursor + count]
            cursor += count
        else:
            chosen = [
                evidence_citation_record(citation, cursor + offset)
                for offset, citation in enumerate(side.citations)
            ]
            cursor += len(chosen)
        sides.append(
            {
                "claim": side.claim,
                "citations": chosen,
                "passages": [
                    {
                        "source": item["source"],
                        "passage": item["passage"],
                        "document_id": item["document_id"],
                        "page": item["page"],
                    }
                    for item in chosen
                    if item["verified"]
                ],
            }
        )
    return sides


def passages_for(citations) -> list[dict]:
    """Verified passages only. Unverified model quotes are not shown as evidence."""
    passages = []
    seen = set()
    for citation in citations:
        if not citation.is_verified:
            continue
        passage = citation.matched_passage.strip()
        if not passage or passage in seen:
            continue
        seen.add(passage)
        passages.append(
            {
                "source": citation.document_name,
                "passage": passage,
                "document_id": citation.document_id,
                "page": citation.page_number,
            }
        )
    return passages


def brief_passages(finding) -> list[dict]:
    return passages_for(finding.citations)


def passage_marks(text: str, passage: str) -> list[tuple[int, int]]:
    """Spans of an exact quoted passage inside extracted text."""
    needle = (passage or "").strip()
    if not needle or not text:
        return []
    marks: list[tuple[int, int]] = []
    start = 0
    while start <= len(text):
        index = text.find(needle, start)
        if index < 0:
            break
        marks.append((index, index + len(needle)))
        start = index + len(needle)
    return marks


def brief_row(finding) -> dict:
    highlight = 0
    order = 0
    category_index = 0
    try:
        highlight = int(finding.metadata.get("highlight_rank") or 0)
    except (TypeError, ValueError):
        highlight = 0
    try:
        order = int(finding.metadata.get("category_order") or 0)
    except (TypeError, ValueError):
        order = 0
    try:
        category_index = int(finding.metadata.get("category_index") or 0)
    except (TypeError, ValueError):
        category_index = 0
    ranked = str(finding.metadata.get("ranked") or "") == "1"
    return {
        "id": finding.finding_id,
        "sentence": finding.ai_description,
        "status": brief_status_word(finding),
        "source": brief_source_name(finding),
        "passages": brief_passages(finding),
        "category": finding.subcategory if ranked else "",
        "highlight": highlight,
        "order": order,
        "category_index": category_index,
        "ranked": ranked,
        "explanation": finding.explanation,
        "finding_type": finding.finding_type,
        "review_state": finding.review_state or "new",
        "when": finding.metadata.get("date_or_sequence", ""),
        "event": finding.metadata.get("event", ""),
        "sides": [
            {"claim": side.claim, "passages": passages_for(side.citations)}
            for side in finding.sides
        ],
    }


def ranking_status(workspace) -> dict:
    """Whether saved findings have been ranked. Ranking is not part of analysis."""
    sections = []
    for section_id in REVIEW_SECTIONS:
        findings = workspace.section_items(section_id)
        ranked = sum(
            1 for finding in findings if str(finding.metadata.get("ranked") or "") == "1"
        )
        sections.append(
            {
                "id": section_id,
                "title": {"facts": "Facts", "timeline": "Timeline", "gaps": "Gaps"}[section_id],
                "findings": len(findings),
                "ranked": ranked,
            }
        )
    present = [section for section in sections if section["findings"]]
    if not present:
        state = "unavailable"
    elif all(section["ranked"] == section["findings"] for section in present):
        state = "complete"
    elif all(section["ranked"] == 0 for section in present):
        state = "not_run"
    else:
        state = "partial"
    return {"state": state, "sections": sections}


def review_groups(findings: list) -> dict | None:
    """Top findings and categories. None when this section has not been ranked."""
    if not any(str(finding.metadata.get("ranked") or "") == "1" for finding in findings):
        return None
    rows = [brief_row(finding) for finding in findings]
    highlights = sorted(
        (row for row in rows if row["highlight"] > 0),
        key=lambda row: row["highlight"],
    )
    grouped: dict[str, list[dict]] = {}
    indexes: dict[str, int] = {}
    for row in rows:
        name = row["category"] or "Other"
        grouped.setdefault(name, []).append(row)
        indexes[name] = min(indexes.get(name, row["category_index"]), row["category_index"])
    categories = []
    for name in sorted(grouped, key=lambda name: (indexes[name], name)):
        categories.append(
            {
                "name": name,
                "rows": sorted(grouped[name], key=lambda row: (row["order"] or 9999, row["sentence"])),
            }
        )
    return {"highlights": highlights, "categories": categories}


def chat_message_payload(message) -> dict:
    """One chat message for the screen. Paths and unverified quotes stay out."""
    citations = []
    for raw in message.citations or []:
        if not isinstance(raw, dict):
            continue
        status = str(raw.get("verification_status") or "")
        if status and status not in {"verified", "verified_with_warnings"}:
            continue
        passage = str(raw.get("matched_passage") or "").strip()
        document_id = str(raw.get("document_id") or "").strip()
        if not passage or not document_id or document_id == "[missing]":
            continue
        page = raw.get("page_number")
        if isinstance(page, bool) or not isinstance(page, int):
            page = None
        citations.append(
            {
                "document_id": document_id,
                "source": str(raw.get("document_name") or "").strip(),
                "page": page,
                "passage": passage,
                "label": str(raw.get("label") or raw.get("document_name") or "Source"),
            }
        )
    return {
        "id": message.message_id,
        "role": message.role,
        "content": message.content,
        "citations": citations,
        "issues": [str(issue) for issue in (message.issues or []) if str(issue).strip()],
    }


def file_row_status(extraction_status: str) -> str:
    """Status word for one file row."""
    if extraction_status == "extracted":
        return "ready"
    if extraction_status in {"needs_ocr", "partial"}:
        return "needs OCR"
    if extraction_status == "failed":
        return "failed"
    return "pending"


def case_payload(case) -> dict:
    return {
        "id": case.id,
        "name": case.name,
        "description": case.description,
        "created_at": case.created_at,
        "updated_at": case.updated_at,
        "opened_at": case.opened_at,
    }


def file_payload(document: Document) -> dict:
    return {
        "id": document.id,
        "name": document.original_filename,
        "file_type": document.file_type,
        "file_size": document.file_size,
        "uploaded_at": document.uploaded_at,
        "status": file_row_status(document.extraction_status),
    }


def _multipart_boundary(content_type: str) -> str:
    if "multipart/form-data" not in content_type.lower():
        raise DeskError(400, "Choose a PDF, DOCX, or TXT file")
    match = re.search(r"""boundary="?([^";]+)""", content_type, re.IGNORECASE)
    if not match:
        raise DeskError(400, "Choose a PDF, DOCX, or TXT file")
    boundary = match.group(1).strip().strip('"')
    try:
        boundary.encode("ascii")
    except UnicodeEncodeError as exc:
        raise DeskError(400, "Choose a PDF, DOCX, or TXT file") from exc
    if not boundary:
        raise DeskError(400, "Choose a PDF, DOCX, or TXT file")
    return boundary


def _field_name(disposition: str) -> str:
    match = re.search(r'\bname="([^"]*)"', disposition, re.IGNORECASE)
    return match.group(1) if match else ""


def _filename_from_disposition(disposition: str) -> str:
    encoded = re.search(r"filename\*=UTF-8''([^;\r\n]+)", disposition, re.IGNORECASE)
    if encoded:
        return unquote(encoded.group(1).strip().strip('"'))
    quoted = re.search(r'\bfilename="([^"]*)"', disposition, re.IGNORECASE)
    if quoted:
        return quoted.group(1)
    plain = re.search(r"\bfilename=([^;\r\n]+)", disposition, re.IGNORECASE)
    if plain:
        return plain.group(1).strip().strip('"')
    return "unnamed"


def parse_uploaded_file(content_type: str, body: bytes) -> tuple[str, bytes]:
    """Return the uploaded file name and bytes from a multipart body.

    The CRLF that introduces the next boundary is not part of the file.
    """
    boundary = _multipart_boundary(content_type)
    fence = b"--" + boundary.encode("ascii")
    for raw_part in body.split(fence):
        part = raw_part
        if part.startswith(b"\r\n"):
            part = part[2:]
        if part.endswith(b"\r\n"):
            part = part[:-2]
        if not part or part == b"--" or part.startswith(b"--"):
            continue
        header_blob, separator, data = part.partition(b"\r\n\r\n")
        if not separator:
            continue
        header_text = header_blob.decode("iso-8859-1", "replace")
        disposition = next(
            (
                line
                for line in header_text.split("\r\n")
                if line.lower().startswith("content-disposition:")
            ),
            "",
        )
        if _field_name(disposition) != "file":
            continue
        return _filename_from_disposition(disposition), data
    raise DeskError(400, "Choose a PDF, DOCX, or TXT file")


class Desk:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.lock = threading.Lock()
        self.storage_error = ""
        ensure_local_directories(settings)
        self.database = Database(settings.database_path)
        self.database.initialize()
        self.documents = DocumentService(
            self.database,
            settings.documents_dir,
            settings.max_upload_bytes,
        )
        try:
            self.documents.reconcile()
        except DocumentStorageError:
            logger.exception("Document storage reconciliation failed")
            self.storage_error = "Document storage could not be verified."
        self._ollama = None
        self._analyzing: set[int] = set()
        self._asking: set[int] = set()
        self._activity_lock = threading.Lock()
        self._activity: dict[int, dict] = {}
        self._outcomes: dict[int, dict] = {}

    def list_cases(self) -> dict:
        with self.lock:
            analyzed = self.database.workspace_analysis_times()
            cases = []
            for case in self.database.list_cases():
                payload = case_payload(case)
                documents = self.documents.list_documents(case.id)
                ready = sum(
                    1 for document in documents if file_row_status(document.extraction_status) == "ready"
                )
                payload["document_count"] = len(documents)
                payload["attention_count"] = len(documents) - ready
                payload["analyzed_at"] = analyzed.get(case.id, "")
                stamps = [case.updated_at, payload["analyzed_at"]]
                stamps.extend(document.uploaded_at for document in documents if document.uploaded_at)
                payload["activity_at"] = max(stamps)
                if not documents:
                    payload["status"] = "No documents"
                elif payload["attention_count"]:
                    payload["status"] = "Needs attention"
                elif payload["analyzed_at"]:
                    payload["status"] = "Analyzed"
                else:
                    payload["status"] = "Ready"
                cases.append(payload)
            return {"cases": cases, "storage_error": self.storage_error}

    def create_case(self, name: str, description: str) -> dict:
        with self.lock:
            case = self.database.create_case(name, description)
            self.documents.ensure_case_vault(case.id)
            return case_payload(case)

    def rename_case(self, case_id: int, name: str, description: str | None) -> dict:
        with self.lock:
            current = self.database.get_case(case_id)
            updated = self.database.update_case(
                case_id,
                name,
                current.description if description is None else description,
            )
            return case_payload(updated)

    def delete_case(self, case_id: int) -> dict:
        with self.lock:
            clear_chat(self.settings.data_dir, case_id)
            result = self.documents.delete_case(case_id)
            if not result.success:
                raise DeskError(409, "Case deletion cleanup was incomplete.")
            return {"ok": True, "deleted_file_count": result.deleted_file_count}

    def mark_opened(self, case_id: int) -> dict:
        with self.lock:
            self.database.get_case(case_id)
            return {"opened_at": self.database.mark_case_opened(case_id)}

    def set_review(self, case_id: int, finding_id: str, state: str) -> dict:
        if state not in _REVIEW_STATES:
            raise DeskError(400, "Choose kept, set aside, or new.")
        with self.lock:
            self.database.get_case(case_id)
            if not self.database.set_finding_review(case_id, finding_id, state):
                raise DeskError(404, "That finding is not in this case.")
            return {"id": finding_id, "review_state": state}

    def set_human_verification(self, case_id: int, finding_id: str, state: str) -> dict:
        """Save a person's check of a finding. Does not call the model or re-check citations."""
        if state not in _CHECK_STATES:
            raise DeskError(400, "Choose confirmed, inaccurate, or clear.")
        with self.lock:
            self.database.get_case(case_id)
            if not self.database.set_finding_human_verification(case_id, finding_id, state):
                raise DeskError(404, "That finding is not in this case.")
            return {"id": finding_id, "human_verification": state}

    def evidence_index(self, case_id: int) -> dict:
        """Findings in this case, with verified passages and citations the check did not accept."""
        with self.lock:
            case = self.database.get_case(case_id)
            workspace = load_case_workspace(self.database, case.id, case.name)
            links = []
            for section_id, title in BRIEF_SECTIONS:
                for finding in ordered_section_items(workspace, section_id):
                    row = brief_row(finding)
                    records = [
                        evidence_citation_record(citation, index)
                        for index, citation in enumerate(finding.citations)
                    ]
                    links.append(
                        {
                            "id": row["id"],
                            "section": section_id,
                            "section_title": title,
                            "sentence": row["sentence"],
                            "status": row["status"],
                            "passages": row["passages"],
                            "citations": records,
                            "sides": evidence_side_records(finding, records),
                            "explanation": row["explanation"],
                            "finding_type": row["finding_type"],
                            "when": row["when"],
                            "human_verification": finding.human_verification or "",
                        }
                    )
            return {"links": links}

    def list_files(self, case_id: int) -> dict:
        with self.lock:
            documents = self.documents.list_documents(case_id)
            return {"files": [file_payload(document) for document in documents]}

    def import_file(self, case_id: int, filename: str, data: bytes) -> dict:
        with self.lock:
            document = self.documents.upload(case_id, filename, data)
            try:
                DocumentExtractor(self.database).extract_and_store(document.id)
            except ExtractionError:
                logger.info("Extraction failed for document id=%s", document.id)
            document = self.database.get_document(document.id)
            payload = file_payload(document)
            notice = ""
            if payload["status"] == "failed":
                notice = "Stored, but text extraction failed."
            elif payload["status"] == "needs OCR":
                notice = "Stored. This file needs OCR."
            return {"file": payload, "notice": notice}

    def delete_file(self, document_id: str) -> dict:
        with self.lock:
            self.documents.delete_document(document_id)
            return {"ok": True}

    def brief(self, case_id: int, section_id: str) -> dict:
        section_id = (section_id or "facts").strip() or "facts"
        allowed = {section for section, _title in BRIEF_SECTIONS}
        if section_id not in allowed:
            raise DeskError(400, "Unknown section")
        with self.lock:
            case = self.database.get_case(case_id)
            workspace = load_case_workspace(self.database, case.id, case.name)
            summary = workspace_section_summary(workspace)
            return {
                "section": section_id,
                "sections": [
                    {"id": section, "title": title, "count": summary.get(section, 0)}
                    for section, title in BRIEF_SECTIONS
                ],
                "rows": [
                    brief_row(finding)
                    for finding in ordered_section_items(workspace, section_id)
                ],
                "review": review_groups(workspace.section_items(section_id)),
                "ranking": ranking_status(workspace),
                "issues": [str(issue) for issue in workspace.issues if str(issue).strip()],
                "notes": [str(item) for item in workspace.unsupported_items if str(item).strip()],
                "analyzed_at": workspace.analyzed_at,
            }

    def _ollama_service(self) -> OllamaService:
        if self._ollama is None:
            self._ollama = OllamaService(self.settings.ollama_host)
        return self._ollama

    def _connection(self):
        try:
            return self._ollama_service().connection_status()
        except OllamaError as exc:
            raise DeskError(503, str(exc)) from exc

    def _extracted_records(self, case_id: int) -> list[tuple[str, tuple]]:
        """Extracted or partial files that have usable text, in case-file order."""
        included = []
        for document in self.documents.list_documents(case_id):
            if document.extraction_status not in {"extracted", "partial"}:
                continue
            text_records = [
                record
                for record in self.database.list_extracted_text(document.id)
                if record.text_content.strip() and not record.requires_ocr
            ]
            if not text_records:
                continue
            included.append(
                (
                    document.original_filename,
                    (
                        document.id,
                        document.original_filename,
                        text_records,
                        document.storage_location,
                        document.file_type,
                    ),
                )
            )
        return included

    def analysis_sources(self, case_id: int) -> dict:
        status = self._connection()
        models = list(status.models) if status.connected else []
        default = choose_default_model(models) if models else None
        with self.lock:
            self.database.get_case(case_id)
            included = [name for name, _record in self._extracted_records(case_id)]
        return {
            "connected": status.connected,
            "message": "" if status.connected else status.message,
            "models": models,
            "default_model": default or "",
            "included": included,
        }

    def _begin_activity(self, case_id: int, **fields) -> None:
        payload = {
            "kind": "analysis",
            "label": "Starting",
            "phase": "starting",
            "index": 1,
            "total": 1,
            "received": 0,
            "started_at": time.time(),
        }
        payload.update(fields)
        with self._activity_lock:
            self._activity[case_id] = payload

    def _update_activity(self, case_id: int, **fields) -> None:
        with self._activity_lock:
            current = self._activity.get(case_id)
            if current is None:
                return
            current.update(fields)

    def _on_model_text(self, case_id: int, text: str) -> None:
        self._update_activity(case_id, phase="writing", received=len(text or ""))

    def _generate_text(self, service, model: str, case_id: int, prompt: str) -> str:
        result = service.generate(
            model,
            prompt,
            temperature=0.0,
            progress_callback=lambda text: self._on_model_text(case_id, text),
        )
        self._update_activity(case_id, phase="checking")
        return result.response

    def _clear_activity(self, case_id: int) -> None:
        with self._activity_lock:
            self._activity.pop(case_id, None)

    def activity(self, case_id: int) -> dict:
        with self.lock:
            self.database.get_case(case_id)
        with self._activity_lock:
            current = self._activity.get(case_id)
            outcome = self._outcomes.get(case_id)
            if not current:
                if outcome:
                    return {"running": False, "outcome": dict(outcome)}
                return {"running": False}
            payload = dict(current)
        payload["running"] = True
        payload["percent"] = activity_percent(payload)
        return payload

    def _complete_analysis(self, case_id: int, outcome: dict) -> None:
        with self._activity_lock:
            self._outcomes[case_id] = dict(outcome)
            self._activity.pop(case_id, None)
        with self.lock:
            self._analyzing.discard(case_id)

    def analyze(self, case_id: int, model: str) -> dict:
        chosen = model.strip() if isinstance(model, str) else ""
        if not chosen:
            raise DeskError(400, "Choose a local model.")
        status = self._connection()
        if not status.connected:
            raise DeskError(503, status.message or "The local model is unavailable.")
        if chosen not in status.models:
            raise DeskError(400, "Choose an installed local model.")

        with self.lock:
            if case_id in self._analyzing:
                raise DeskError(409, "Analysis is already running for this case.")
            case = self.database.get_case(case_id)
            extracted = self._extracted_records(case_id)
            if not extracted:
                raise DeskError(400, "No extracted documents to analyze.")
            self._analyzing.add(case_id)
            names = [name for name, _record in extracted]
            records = [record for _name, record in extracted]
            try:
                workspace = load_case_workspace(self.database, case.id, case.name)
            except Exception:
                logger.exception(
                    "Failed to load workspace for case id=%s before analysis",
                    case.id,
                )
                workspace = empty_workspace(case.id, case.name)

        with self._activity_lock:
            self._outcomes.pop(case_id, None)
        self._begin_activity(
            case_id,
            kind="analysis",
            label="Starting",
            phase="starting",
            index=1,
            total=len(FULL_ANALYSIS),
        )
        threading.Thread(
            target=self._run_analysis,
            args=(case_id, chosen, names, records, workspace),
            daemon=True,
        ).start()
        return {"started": True, "included": names, "model": chosen}

    def organize(self, case_id: int, model: str) -> dict:
        """Rank and categorize findings already saved for this case."""
        chosen = model.strip() if isinstance(model, str) else ""
        if not chosen:
            raise DeskError(400, "Choose a local model.")
        status = self._connection()
        if not status.connected:
            raise DeskError(503, status.message or "The local model is unavailable.")
        if chosen not in status.models:
            raise DeskError(400, "Choose an installed local model.")
        with self.lock:
            if case_id in self._analyzing:
                raise DeskError(409, "Analysis is already running for this case.")
            case = self.database.get_case(case_id)
            try:
                workspace = load_case_workspace(self.database, case.id, case.name)
            except Exception:
                logger.exception("Failed to load workspace for case id=%s before organize", case.id)
                workspace = empty_workspace(case.id, case.name)
            if not any(workspace.section_items(section_id) for section_id in REVIEW_SECTIONS):
                raise DeskError(400, "No findings to organize.")
            self._analyzing.add(case_id)
        with self._activity_lock:
            self._outcomes.pop(case_id, None)
        self._begin_activity(
            case_id,
            kind="analysis",
            label="Rank key facts",
            phase="starting",
            index=1,
            total=len(REVIEW_SECTIONS),
        )
        threading.Thread(
            target=self._run_organize,
            args=(case_id, chosen, workspace),
            daemon=True,
        ).start()
        return {"started": True, "model": chosen}

    def _run_organize(self, case_id: int, chosen: str, workspace) -> None:
        error = ""
        try:
            service = self._ollama_service()
            labels = {
                "facts": "Rank key facts",
                "timeline": "Rank timeline",
                "gaps": "Rank gaps",
            }
            for index, section_id in enumerate(REVIEW_SECTIONS, start=1):
                label = labels[section_id]
                self._update_activity(
                    case_id,
                    label=label,
                    phase="writing",
                    index=index,
                    total=len(REVIEW_SECTIONS),
                    received=0,
                )
                findings = workspace.section_items(section_id)
                if not findings:
                    continue
                try:
                    marks = rank_section(
                        findings,
                        lambda prompt, service=service: self._generate_text(service, chosen, case_id, prompt),
                        section_id,
                    )
                    workspace = apply_rank_marks(workspace, section_id, marks)
                except Exception:
                    logger.exception("Ranking failed for case id=%s section=%s", case_id, section_id)
                    message = f"{label} could not be finished."
                    if message not in workspace.issues:
                        workspace.issues.append(message)
            self._update_activity(case_id, phase="saving", label="Saving the workspace")
            with self.lock:
                self.database.get_case(case_id)
                save_case_workspace(self.database, workspace)
        except DeskError as exc:
            error = exc.message
        except LookupError:
            error = "This case is no longer available."
        except Exception:
            logger.exception("Organize failed for case id=%s", case_id)
            error = "The findings could not be organized."
        finally:
            self._complete_analysis(
                case_id,
                {
                    "organized": True,
                    "included": [],
                    "model": chosen,
                    "issues": list(workspace.issues),
                    "parts": 1,
                    "error": error,
                },
            )

    def _run_analysis(self, case_id: int, chosen: str, names: list[str], records: list, workspace) -> None:
        part_count = 1
        run_issues: list[str] = []
        error = ""
        try:
            workspace.issues.clear()
            service = self._ollama_service()
            units = build_evidence_units(records)
            batches = evidence_batches(units)
            part_count = max(1, len(batches))
            identify_passes: list[tuple[str, int]] = []
            for part_index, batch in enumerate(batches, start=1):
                evidence = format_evidence_context(batch)
                if part_count > 1:
                    evidence = (
                        f"This is part {part_index} of {part_count} of the case documents. "
                        "Use only this part.\n\n"
                        + evidence
                    )
                identify_passes.append((evidence, part_index))
            # One findings batch for timeline and one for gaps, until the cited list is known.
            step_total = len(identify_passes) + 3
            self._update_activity(
                case_id,
                total=step_total,
                parts=part_count,
                part=1 if part_count else 0,
            )
            replaced: set[str] = set()

            def run_pass(
                function_id: str,
                context: str,
                part_index: int,
                step_index: int,
                source: str = "documents",
                parts: int | None = None,
            ) -> None:
                nonlocal workspace
                label = ANALYSIS_FUNCTIONS[function_id]["label"]
                self._update_activity(
                    case_id,
                    label=label,
                    phase="writing",
                    index=step_index,
                    total=step_total,
                    part=part_index,
                    parts=part_count if parts is None else parts,
                    received=0,
                )
                try:
                    prompt = build_analysis_prompt(function_id, context, source=source)
                    result = service.generate(
                        chosen,
                        prompt,
                        temperature=0.0,
                        progress_callback=lambda text: self._on_model_text(case_id, text),
                    )
                    self._update_activity(case_id, phase="checking")
                    analysis_result = validate_analysis_response(
                        function_id,
                        result.response,
                        units,
                    )
                    if analysis_result.parse_status == "structured":
                        workspace = merge_analysis_result(
                            workspace,
                            analysis_result,
                            replace_target_sections=function_id not in replaced,
                        )
                        replaced.add(function_id)
                    else:
                        message = f"{analysis_result.function_label} failed validation."
                        run_issues.append(message)
                        if message not in workspace.issues:
                            workspace.issues.append(message)
                except OllamaTimeoutError:
                    message = f"{label} timed out and was skipped."
                    run_issues.append(message)
                    if message not in workspace.issues:
                        workspace.issues.append(message)
                except OllamaError as exc:
                    message = f"{label} failed: {exc}"
                    run_issues.append(message)
                    if message not in workspace.issues:
                        workspace.issues.append(message)

            step_index = 0
            for evidence, part_index in identify_passes:
                step_index += 1
                run_pass("identify", evidence, part_index, step_index)
            finding_contexts = cited_finding_contexts(workspace.section_items("facts"))
            if finding_contexts:
                follow_ups = [
                    (context, "findings", index if len(finding_contexts) > 1 else 0)
                    for index, context in enumerate(finding_contexts, start=1)
                ]
                follow_parts = len(finding_contexts)
            else:
                follow_ups = [(evidence, "documents", part_index) for evidence, part_index in identify_passes]
                follow_parts = part_count
            step_total = len(identify_passes) + (len(follow_ups) * 2) + 1
            self._update_activity(case_id, total=step_total, parts=part_count)
            for function_id in ("timeline", "gaps"):
                for context, source, part_index in follow_ups:
                    step_index += 1
                    run_pass(function_id, context, part_index, step_index, source, follow_parts)
            step_index += 1
            comparison = format_findings_context(workspace)
            run_pass("contradictions", comparison, 0, step_index)
            if finding_contexts:
                note = (
                    "Timeline and gaps were taken from the cited key-fact findings. "
                    "A date or a missing fact that was never extracted as a cited finding is not listed."
                )
                if note not in workspace.unsupported_items:
                    workspace.unsupported_items.append(note)
            if part_count > 1:
                note = (
                    f"The documents were read in {part_count} parts "
                    "so text after the first portion was included."
                )
                if note not in workspace.unsupported_items:
                    workspace.unsupported_items.append(note)
            self._update_activity(case_id, phase="saving", label="Saving the workspace")
            try:
                with self.lock:
                    self.database.get_case(case_id)
                    save_case_workspace(self.database, workspace)
            except LookupError:
                raise
            except Exception:
                logger.exception("Failed to persist workspace for case id=%s", case_id)
                raise DeskError(500, "The workspace could not be saved.") from None
        except DeskError as exc:
            error = exc.message
        except LookupError:
            error = "This case is no longer available."
        except Exception:
            logger.exception("Analysis failed for case id=%s", case_id)
            error = "The analysis could not be finished."
        finally:
            self._complete_analysis(
                case_id,
                {
                    "included": names,
                    "model": chosen,
                    "issues": run_issues,
                    "parts": part_count,
                    "error": error,
                },
            )

    def _chat_messages(self, case_id: int) -> list[dict]:
        return [chat_message_payload(message) for message in load_chat(self.settings.data_dir, case_id)]

    def ask_thread(self, case_id: int) -> dict:
        status = self._connection()
        models = list(status.models) if status.connected else []
        default = choose_default_model(models) if models else None
        with self.lock:
            self.database.get_case(case_id)
            ready = bool(self._extracted_records(case_id))
            messages = self._chat_messages(case_id)
        return {
            "connected": status.connected,
            "message": "" if status.connected else status.message,
            "models": models,
            "default_model": default or "",
            "ready": ready,
            "messages": messages,
        }

    def ask(self, case_id: int, question: str, model: str) -> dict:
        asked = question.strip() if isinstance(question, str) else ""
        if not asked:
            raise DeskError(400, "Ask a question about this case.")
        if len(asked) > 4000:
            raise DeskError(400, "Ask a shorter question.")
        chosen = model.strip() if isinstance(model, str) else ""
        if not chosen:
            raise DeskError(400, "Choose a local model.")
        status = self._connection()
        if not status.connected:
            raise DeskError(503, status.message or "The local model is unavailable.")
        if chosen not in status.models:
            raise DeskError(400, "Choose an installed local model.")

        with self.lock:
            if case_id in self._asking:
                raise DeskError(409, "A question is already being answered for this case.")
            self.database.get_case(case_id)
            extracted = self._extracted_records(case_id)
            if not extracted:
                raise DeskError(400, "No extracted documents to ask about.")
            self._asking.add(case_id)
            records = [record for _name, record in extracted]
            messages = load_chat(self.settings.data_dir, case_id)

        try:
            self._begin_activity(
                case_id,
                kind="question",
                label="Answer",
                phase="writing",
                index=1,
                total=1,
            )
            units = build_evidence_units(records)
            prompt = build_evidence_prompt(asked, format_evidence_context(units))
            service = self._ollama_service()
            result = service.generate(
                chosen,
                prompt,
                temperature=0.0,
                progress_callback=lambda text: self._on_model_text(case_id, text),
            )
            self._update_activity(case_id, phase="checking")
            analysis = verify_analysis(result.response, units)
            if analysis.answer_summary.strip():
                answer = analysis.answer_summary.strip()
            elif analysis.findings:
                answer = analysis.findings[0].claim
            else:
                answer = result.response.strip()
            citations = []
            seen = set()
            for finding in analysis.findings:
                for citation in finding.citations:
                    if not citation.is_verified:
                        continue
                    passage = citation.matched_passage.strip()
                    if not passage or not citation.document_id:
                        continue
                    key = (citation.document_id, citation.page_number, passage)
                    if key in seen:
                        continue
                    seen.add(key)
                    citations.append(
                        {
                            "document_id": citation.document_id,
                            "document_name": citation.document_name,
                            "page_number": citation.page_number,
                            "quoted_passage": passage,
                            "matched_passage": passage,
                            "file_type": citation.file_type,
                            "label": citation_link_label(citation),
                            "verification_status": citation.verification_status,
                        }
                    )
            issues = list(analysis.issues)
            if analysis.parse_status != "structured":
                issues.append("Response could not be fully structured; treat carefully.")
            messages = append_exchange(
                messages,
                question=asked,
                answer=answer,
                model=result.model,
                citations=citations,
                issues=issues,
            )
            self._update_activity(case_id, phase="saving", label="Saving the answer")
            try:
                with self.lock:
                    self.database.get_case(case_id)
                    save_chat(self.settings.data_dir, case_id, messages)
            except LookupError:
                raise
            except Exception:
                logger.exception("Failed to persist chat for case id=%s", case_id)
                raise DeskError(500, "The conversation could not be saved.") from None
        except DeskError:
            raise
        except OllamaError as exc:
            raise DeskError(503, str(exc)) from exc
        finally:
            self._clear_activity(case_id)
            with self.lock:
                self._asking.discard(case_id)
        with self.lock:
            return {"messages": self._chat_messages(case_id)}

    def clear_questions(self, case_id: int) -> dict:
        with self.lock:
            self.database.get_case(case_id)
            clear_chat(self.settings.data_dir, case_id)
        return {"ok": True}

    def source(self, document_id: str, page: int | None) -> dict:
        with self.lock:
            document = self.database.get_document(document_id)
            records = list(self.database.list_extracted_text(document_id))
            file_type = (document.file_type or "").lower()
            name = document.original_filename
            location = document.storage_location
        page_count = pdf_page_count(location) if file_type == "pdf" else None
        chosen: int | None = None
        if file_type == "pdf" and page is not None:
            if page_count is None or page < 1 or page > page_count:
                raise DeskError(400, "That page is not in this file.")
            chosen = page
            text = next(
                (record.text_content for record in records if record.page_number == chosen),
                "",
            )
        else:
            text = "\n\n".join(
                record.text_content
                for record in records
                if record.text_content.strip() and not record.requires_ocr
            )
        return {
            "id": document_id,
            "name": name,
            "file_type": file_type,
            "page": chosen,
            "page_count": page_count if file_type == "pdf" else None,
            "text": text,
        }

    def page_image(self, document_id: str, page: int) -> bytes:
        with self.lock:
            document = self.database.get_document(document_id)
            file_type = (document.file_type or "").lower()
            location = document.storage_location
        if file_type != "pdf":
            raise DeskError(404, "This file has no page preview.")
        count = pdf_page_count(location)
        if count is None or page < 1 or page > count:
            raise DeskError(400, "That page is not in this file.")
        image = render_pdf_page_image(location, page)
        if not image:
            raise DeskError(404, "This page could not be shown.")
        return image


class _LoopbackServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def serve(desk: Desk, host: str = "127.0.0.1", port: int = 0) -> _LoopbackServer:
    if host != "127.0.0.1":
        raise ValueError("The case screen binds to 127.0.0.1 only")
    return _LoopbackServer((host, port), _handler(desk))


def _handler(desk: Desk):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args) -> None:
            logger.info("%s %s", self.command, urlparse(self.path).path)

        def do_GET(self) -> None:
            self._guard()

        def do_POST(self) -> None:
            self._guard()

        def do_PATCH(self) -> None:
            self._guard()

        def do_DELETE(self) -> None:
            self._guard()

        def _guard(self) -> None:
            if not self._is_local():
                self._json(403, {"error": "This screen is only available on this machine."})
                return
            try:
                self._route()
            except DeskError as exc:
                self._json(exc.status, {"error": exc.message})
            except json.JSONDecodeError:
                self._json(400, {"error": "Expected a JSON object"})
            except LookupError as exc:
                self._json(404, {"error": str(exc) or "Not found"})
            except InvalidDocumentError as exc:
                self._json(400, {"error": str(exc)})
            except DuplicateDocumentError as exc:
                self._json(409, {"error": str(exc)})
            except DocumentStorageError as exc:
                self._json(500, {"error": str(exc)})
            except ValueError as exc:
                self._json(400, {"error": str(exc)})
            except Exception:
                logger.exception("Case screen request failed")
                try:
                    self._json(500, {"error": "The request could not be completed."})
                except Exception:
                    logger.exception("Case screen could not send an error response")

        def _is_local(self) -> bool:
            port = int(self.server.server_address[1])
            host = (self.headers.get("Host") or "").strip().lower()
            allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
            if host not in allowed:
                return False
            origin = (self.headers.get("Origin") or "").strip().rstrip("/")
            if origin and origin not in {
                f"http://127.0.0.1:{port}",
                f"http://localhost:{port}",
            }:
                return False
            return True

        def _route(self) -> None:
            path = urlparse(self.path).path or "/"
            if path != "/" and path.endswith("/"):
                path = path[:-1]
            method = self.command

            if path == "/health" and method == "GET":
                self._json(200, {"ok": True})
                return
            if path == "/" and method == "GET":
                self._send(200, _page_bytes(), "text/html; charset=utf-8")
                return
            if path == "/api/cases" and method == "GET":
                self._json(200, desk.list_cases())
                return
            if path == "/api/cases" and method == "POST":
                data = self._read_json()
                case = desk.create_case(self._case_name(data), self._case_notes(data))
                self._json(201, {"case": case})
                return
            case_match = _CASE_ONE.fullmatch(path)
            if case_match and method == "PATCH":
                data = self._read_json()
                case = desk.rename_case(
                    int(case_match.group(1)),
                    self._case_name(data),
                    self._optional_notes(data),
                )
                self._json(200, {"case": case})
                return
            if case_match and method == "DELETE":
                self._json(200, desk.delete_case(int(case_match.group(1))))
                return
            files_match = _CASE_FILES.fullmatch(path)
            if files_match and method == "GET":
                self._json(200, desk.list_files(int(files_match.group(1))))
                return
            if files_match and method == "POST":
                filename, data = self._read_upload()
                self._json(201, desk.import_file(int(files_match.group(1)), filename, data))
                return
            evidence_match = _CASE_EVIDENCE.fullmatch(path)
            if evidence_match and method == "GET":
                self._json(200, desk.evidence_index(int(evidence_match.group(1))))
                return
            opened_match = _CASE_OPENED.fullmatch(path)
            if opened_match and method == "POST":
                self._json(200, desk.mark_opened(int(opened_match.group(1))))
                return
            review_match = _CASE_REVIEW.fullmatch(path)
            if review_match and method == "POST":
                data = self._read_json()
                state = data.get("state")
                if not isinstance(state, str):
                    raise DeskError(400, "Choose kept, set aside, or new.")
                self._json(
                    200,
                    desk.set_review(int(review_match.group(1)), review_match.group(2), state),
                )
                return
            check_match = _CASE_CHECK.fullmatch(path)
            if check_match and method == "POST":
                data = self._read_json()
                state = data.get("state")
                if not isinstance(state, str):
                    raise DeskError(400, "Choose confirmed, inaccurate, or clear.")
                self._json(
                    200,
                    desk.set_human_verification(
                        int(check_match.group(1)),
                        check_match.group(2),
                        state,
                    ),
                )
                return
            brief_match = _CASE_BRIEF.fullmatch(path)
            if brief_match and method == "GET":
                section = parse_qs(urlparse(self.path).query).get("section", ["facts"])[0]
                self._json(200, desk.brief(int(brief_match.group(1)), section))
                return
            activity_match = _CASE_ACTIVITY.fullmatch(path)
            if activity_match and method == "GET":
                self._json(200, desk.activity(int(activity_match.group(1))))
                return
            analyze_match = _CASE_ANALYZE.fullmatch(path)
            if analyze_match and method == "GET":
                self._json(200, desk.analysis_sources(int(analyze_match.group(1))))
                return
            if analyze_match and method == "POST":
                data = self._read_json()
                model = data.get("model")
                if not isinstance(model, str):
                    raise DeskError(400, "Choose a local model.")
                self._json(200, desk.analyze(int(analyze_match.group(1)), model))
                return
            organize_match = _CASE_ORGANIZE.fullmatch(path)
            if organize_match and method == "POST":
                data = self._read_json()
                model = data.get("model")
                if not isinstance(model, str):
                    raise DeskError(400, "Choose a local model.")
                self._json(200, desk.organize(int(organize_match.group(1)), model))
                return
            ask_match = _CASE_ASK.fullmatch(path)
            if ask_match and method == "GET":
                self._json(200, desk.ask_thread(int(ask_match.group(1))))
                return
            if ask_match and method == "POST":
                data = self._read_json()
                question = data.get("question")
                model = data.get("model")
                if not isinstance(question, str):
                    raise DeskError(400, "Ask a question about this case.")
                if not isinstance(model, str):
                    raise DeskError(400, "Choose a local model.")
                self._json(200, desk.ask(int(ask_match.group(1)), question, model))
                return
            if ask_match and method == "DELETE":
                self._json(200, desk.clear_questions(int(ask_match.group(1))))
                return
            source_match = _FILE_SOURCE.fullmatch(path)
            if source_match and method == "GET":
                self._json(200, desk.source(source_match.group(1), self._page_query()))
                return
            page_match = _FILE_PAGE.fullmatch(path)
            if page_match and method == "GET":
                page = self._page_query()
                if page is None:
                    raise DeskError(400, "That page is not in this file.")
                self._send(200, desk.page_image(page_match.group(1), page), "image/png")
                return
            file_match = _FILE_ONE.fullmatch(path)
            if file_match and method == "DELETE":
                self._json(200, desk.delete_file(file_match.group(1)))
                return
            if (
                path in {"/api/cases"}
                or case_match
                or files_match
                or brief_match
                or evidence_match
                or opened_match
                or review_match
                or check_match
                or analyze_match
                or organize_match
                or activity_match
                or ask_match
                or source_match
                or page_match
                or file_match
            ):
                self._json(405, {"error": "Method not allowed"})
                return
            self._json(404, {"error": "Not found"})

        def _page_query(self) -> int | None:
            raw = parse_qs(urlparse(self.path).query).get("page", [None])[0]
            if raw is None or str(raw).strip() == "":
                return None
            if not str(raw).isdigit() or int(raw) < 1:
                raise DeskError(400, "That page is not in this file.")
            return int(raw)

        def _case_name(self, data: dict) -> str:
            name = data.get("name")
            if not isinstance(name, str):
                raise DeskError(400, "Case name is required")
            return name

        def _case_notes(self, data: dict) -> str:
            notes = self._optional_notes(data)
            return "" if notes is None else notes

        def _optional_notes(self, data: dict) -> str | None:
            if "description" not in data:
                return None
            notes = data.get("description")
            if not isinstance(notes, str):
                raise DeskError(400, "Expected text")
            return notes

        def _read_json(self) -> dict:
            raw = self._read_body(_JSON_LIMIT)
            if not raw:
                raise DeskError(400, "Expected a JSON object")
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise DeskError(400, "Expected a JSON object") from exc
            data = json.loads(text)
            if not isinstance(data, dict):
                raise DeskError(400, "Expected a JSON object")
            return data

        def _read_upload(self) -> tuple[str, bytes]:
            limit = desk.settings.max_upload_bytes + _UPLOAD_OVERHEAD
            body = self._read_body(limit)
            content_type = self.headers.get("Content-Type", "")
            return parse_uploaded_file(content_type, body)

        def _read_body(self, limit: int) -> bytes:
            raw_length = self.headers.get("Content-Length")
            if raw_length is None or not raw_length.strip().isdigit():
                raise DeskError(411, "Content-Length is required")
            length = int(raw_length)
            if length > limit:
                self.close_connection = True
                raise DeskError(413, "The uploaded file exceeds the configured size limit")
            return self.rfile.read(length)

        def _json(self, status: int, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send(status, body, "application/json; charset=utf-8")

        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

    return Handler


def _port_from_env() -> int:
    raw = os.getenv("VERITAXON_DESK_PORT", "8765").strip()
    try:
        port = int(raw)
    except ValueError:
        return 8765
    if 0 <= port <= 65535:
        return port
    return 8765


def main() -> None:
    settings = Settings.load()
    configure_logging(settings.log_dir)
    desk = Desk(settings)
    server = serve(desk, port=_port_from_env())
    host, port = server.server_address
    logger.info("Case screen http://%s:%s", host, port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("Case screen stopped")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
