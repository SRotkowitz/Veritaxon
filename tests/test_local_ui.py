import http.client
import json
import threading
from pathlib import Path

import pytest

from app.ai_service import OllamaConnectionStatus, OllamaError, OllamaResult, OllamaTimeoutError
from app.case_chat import ChatMessage, chat_path, load_chat, save_chat
from app.analysis import FindingSide
from app.citations import VerifiedCitation
from app.config import Settings
from app.database import Document
from app.local_ui import (
    Desk,
    activity_percent,
    brief_status_word,
    file_row_status,
    parse_uploaded_file,
    passage_marks,
    serve,
)
from app.workspace import CaseWorkspace, WorkspaceFinding, load_case_workspace, save_case_workspace


@pytest.mark.parametrize(
    ("raw", "label"),
    [
        ("extracted", "ready"),
        ("needs_ocr", "needs OCR"),
        ("partial", "needs OCR"),
        ("failed", "failed"),
        ("pending", "pending"),
        ("", "pending"),
    ],
)
def test_file_row_status(raw: str, label: str) -> None:
    assert file_row_status(raw) == label


def test_parser_keeps_file_bytes() -> None:
    content = b"%PDF-1.4\n%\x00\xff binary\r\nkeep\r\n"
    boundary = "----veritaxonboundary7"
    body = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="file"; filename="scan.pdf"\r\n'
        "Content-Type: application/pdf\r\n\r\n"
    ).encode() + content + f"\r\n--{boundary}--\r\n".encode()
    name, data = parse_uploaded_file(
        f"multipart/form-data; boundary={boundary}",
        body,
    )
    assert name == "scan.pdf"
    assert data == content


def test_serve_rejects_public_bind() -> None:
    with pytest.raises(ValueError, match="127.0.0.1"):
        serve(None, host="0.0.0.0")  # type: ignore[arg-type]


def _settings(tmp_path: Path, max_upload_bytes: int = 1024 * 1024) -> Settings:
    return Settings(
        project_root=tmp_path,
        data_dir=tmp_path / "data",
        database_path=tmp_path / "data" / "veritaxon.db",
        log_dir=tmp_path / "logs",
        documents_dir=tmp_path / "data" / "documents",
        max_upload_bytes=max_upload_bytes,
        ollama_host="http://127.0.0.1:11434",
    )


def _start(tmp_path: Path, max_upload_bytes: int = 1024 * 1024):
    desk = Desk(_settings(tmp_path, max_upload_bytes))
    server = serve(desk)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    last_error: Exception | None = None
    for _ in range(50):
        try:
            status, _payload, _content_type = _request(server, "GET", "/health")
            if status == 200:
                return server, desk, thread
        except OSError as exc:
            last_error = exc
        threading.Event().wait(0.02)
    raise RuntimeError(f"desk server did not start on {host}:{port}: {last_error}")


def _stop(server, thread: threading.Thread) -> None:
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


@pytest.fixture
def desk_http(tmp_path: Path):
    server, desk, thread = _start(tmp_path)
    try:
        yield server, desk
    finally:
        _stop(server, thread)


def _request(server, method: str, path: str, body: bytes | None = None, headers: dict | None = None):
    host, port = server.server_address
    connection = http.client.HTTPConnection(host, port, timeout=10)
    connection.request(method, path, body=body, headers=headers or {})
    response = connection.getresponse()
    payload = response.read()
    status = response.status
    content_type = response.getheader("Content-Type")
    connection.close()
    return status, payload, content_type


def _json(server, method: str, path: str, payload: dict | None = None, headers: dict | None = None):
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    request_headers = {"Content-Type": "application/json"}
    if headers:
        request_headers.update(headers)
    status, raw, _content_type = _request(server, method, path, body, request_headers)
    return status, json.loads(raw.decode("utf-8"))


def _upload(server, case_id: int, filename: str, content: bytes):
    boundary = "----veritaxontestboundary"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        "Content-Type: text/plain\r\n\r\n"
    ).encode() + content + f"\r\n--{boundary}--\r\n".encode()
    status, raw, _content_type = _request(
        server,
        "POST",
        f"/api/cases/{case_id}/files",
        body,
        {"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    return status, json.loads(raw.decode("utf-8"))


def test_server_binds_loopback(desk_http) -> None:
    server, _desk = desk_http
    assert server.server_address[0] == "127.0.0.1"


def test_page_is_the_case_file_screen(desk_http) -> None:
    server, _desk = desk_http
    status, payload, content_type = _request(server, "GET", "/")
    page = payload.decode("utf-8")
    assert status == 200
    assert content_type.startswith("text/html")
    assert "Cases" in page
    assert "Import" in page
    assert "Rename" in page
    assert "Delete case" in page
    assert "Delete file" in page
    assert "file-row" in page
    assert "needs OCR" in page
    assert ">Documents</button>" in page
    assert "Case library" in page
    assert ">Analysis</button>" in page
    assert ">Evidence</button>" in page
    assert ">Chat</button>" in page
    assert 'id="brief"' in page
    assert 'id="brief-issues"' in page
    assert 'id="brief-notes"' in page
    assert 'id="analyze"' in page
    assert 'id="analyze-model"' in page
    assert 'id="analyze-progress"' in page
    assert 'id="ranking-status"' in page
    assert 'id="brief-ranking"' in page
    assert 'id="analyze-progress-track"' in page
    assert 'id="ask-progress"' in page
    assert 'role="progressbar"' in page
    assert "Setup" in page
    assert 'id="reader" hidden' in page
    assert "Extracted text" in page
    assert 'id="ask"' in page
    assert ">Ask</button>" in page
    assert "storage_location" not in page


def test_create_list_and_rename_case(desk_http) -> None:
    server, desk = desk_http
    status, created = _json(
        server,
        "POST",
        "/api/cases",
        {"name": "  Harper matter  ", "description": "Notes"},
    )
    assert status == 201
    case_id = created["case"]["id"]
    assert created["case"]["name"] == "Harper matter"
    assert created["case"]["description"] == "Notes"
    assert desk.documents.case_vault_path(case_id).is_dir()
    assert "documents" not in json.dumps(created)

    status, listing = _json(server, "GET", "/api/cases")
    assert status == 200
    assert listing["cases"][0]["name"] == "Harper matter"
    assert listing["cases"][0]["document_count"] == 0
    assert listing["cases"][0]["status"] == "No documents"
    assert listing["cases"][0]["opened_at"] == ""
    opened = _json(server, "POST", f"/api/cases/{case_id}/opened")[1]
    assert opened["opened_at"]
    listed = _json(server, "GET", "/api/cases")[1]["cases"][0]
    assert listed["opened_at"] == opened["opened_at"]
    assert listed["updated_at"] == listing["cases"][0]["updated_at"]
    assert _json(server, "GET", f"/api/cases/{case_id}/evidence")[1]["links"] == []

    status, renamed = _json(
        server,
        "PATCH",
        f"/api/cases/{case_id}",
        {"name": "Harper renamed"},
    )
    assert status == 200
    assert renamed["case"]["name"] == "Harper renamed"
    assert renamed["case"]["description"] == "Notes"

    status, rejected = _json(server, "POST", "/api/cases", {"name": "   "})
    assert status == 400
    assert rejected["error"]


def test_import_lists_one_row_per_file(desk_http) -> None:
    server, desk = desk_http
    case_id = _json(server, "POST", "/api/cases", {"name": "Files"})[1]["case"]["id"]
    content = b"line1\r\nline2\r\n"
    status, imported = _upload(server, case_id, "case notes.txt", content)
    assert status == 201
    assert imported["file"]["name"] == "case notes.txt"
    assert imported["file"]["status"] == "ready"
    assert imported["notice"] == ""
    stored = desk.documents.list_documents(case_id)[0]
    assert Path(stored.storage_location).read_bytes() == content

    status, second = _upload(server, case_id, "other.txt", b"different\n")
    assert status == 201
    assert second["file"]["status"] == "ready"

    status, listing = _json(server, "GET", f"/api/cases/{case_id}/files")
    assert status == 200
    assert {item["name"] for item in listing["files"]} == {"case notes.txt", "other.txt"}
    assert all(item["status"] == "ready" for item in listing["files"])
    assert "storage_location" not in json.dumps(listing)
    assert str(desk.settings.documents_dir) not in json.dumps(listing)


def test_import_reports_failed_extraction(desk_http) -> None:
    server, _desk = desk_http
    case_id = _json(server, "POST", "/api/cases", {"name": "Blank"})[1]["case"]["id"]
    status, imported = _upload(server, case_id, "blank.txt", b"   \n")
    assert status == 201
    assert imported["file"]["status"] == "failed"
    assert "failed" in imported["notice"].lower()
    listing = _json(server, "GET", f"/api/cases/{case_id}/files")[1]
    assert listing["files"][0]["status"] == "failed"


def test_file_rows_use_ocr_and_failed_words(desk_http) -> None:
    server, desk = desk_http
    case_id = _json(server, "POST", "/api/cases", {"name": "Status"})[1]["case"]["id"]
    file_id = _upload(server, case_id, "scan.txt", b"page text\n")[1]["file"]["id"]

    desk.database.replace_extracted_text(
        file_id,
        case_id,
        [(1, "page 1", "", True)],
        status="needs_ocr",
        error="ocr",
    )
    listing = _json(server, "GET", f"/api/cases/{case_id}/files")[1]
    assert listing["files"][0]["status"] == "needs OCR"

    desk.database.replace_extracted_text(
        file_id,
        case_id,
        [(1, "page 1", "some text", False), (2, "page 2", "", True)],
        status="partial",
        error="partial",
    )
    listing = _json(server, "GET", f"/api/cases/{case_id}/files")[1]
    assert listing["files"][0]["status"] == "needs OCR"

    desk.database.replace_extracted_text(file_id, case_id, [], status="failed", error="failed")
    listing = _json(server, "GET", f"/api/cases/{case_id}/files")[1]
    assert listing["files"][0]["status"] == "failed"


def test_pending_file_stays_pending(desk_http) -> None:
    server, desk = desk_http
    case_id = _json(server, "POST", "/api/cases", {"name": "Queued"})[1]["case"]["id"]
    desk.database.add_document(
        Document(
            id="11111111-1111-1111-1111-111111111111",
            case_id=case_id,
            original_filename="queued.txt",
            file_type="txt",
            file_size=4,
            storage_location=str(desk.settings.documents_dir / "not-a-real-path.txt"),
            uploaded_at="2026-12-04T00:00:00+00:00",
            processing_status="stored",
            sha256="a" * 64,
            extraction_status="pending",
        )
    )
    listing = _json(server, "GET", f"/api/cases/{case_id}/files")[1]
    assert listing["files"][0]["status"] == "pending"
    assert "not-a-real-path" not in json.dumps(listing)


def test_import_rejects_invalid_and_duplicate(desk_http) -> None:
    server, _desk = desk_http
    case_id = _json(server, "POST", "/api/cases", {"name": "Rejects"})[1]["case"]["id"]
    status, rejected = _upload(server, case_id, "notes.exe", b"hello")
    assert status == 400
    assert "PDF" in rejected["error"]
    assert _json(server, "GET", f"/api/cases/{case_id}/files")[1]["files"] == []

    assert _upload(server, case_id, "memo.txt", b"same\n")[0] == 201
    status, duplicate = _upload(server, case_id, "copy.txt", b"same\n")
    assert status == 409
    assert duplicate["error"]
    assert len(_json(server, "GET", f"/api/cases/{case_id}/files")[1]["files"]) == 1


def test_delete_file(desk_http) -> None:
    server, desk = desk_http
    case_id = _json(server, "POST", "/api/cases", {"name": "Remove file"})[1]["case"]["id"]
    _upload(server, case_id, "memo.txt", b"keep me\n")
    stored = desk.documents.list_documents(case_id)[0]
    path = Path(stored.storage_location)
    assert path.is_file()

    status, payload = _json(server, "DELETE", f"/api/files/{stored.id}")
    assert status == 200
    assert payload["ok"] is True
    assert not path.exists()
    assert desk.documents.list_documents(case_id) == []


def test_delete_case_removes_files_and_chat(desk_http) -> None:
    server, desk = desk_http
    case_id = _json(server, "POST", "/api/cases", {"name": "Remove case"})[1]["case"]["id"]
    _upload(server, case_id, "memo.txt", b"gone\n")
    stored = desk.documents.list_documents(case_id)[0]
    path = Path(stored.storage_location)
    save_chat(
        desk.settings.data_dir,
        case_id,
        [ChatMessage(role="user", content="Hello")],
    )
    chat_file = chat_path(desk.settings.data_dir, case_id)
    assert chat_file.is_file()

    status, payload = _json(server, "DELETE", f"/api/cases/{case_id}")
    assert status == 200
    assert payload["ok"] is True
    assert not path.exists()
    assert not chat_file.exists()
    assert _json(server, "GET", "/api/cases")[1]["cases"] == []


def test_missing_case_and_foreign_host(desk_http) -> None:
    server, _desk = desk_http
    status, payload = _json(server, "GET", "/api/cases/999/files")
    assert status == 404
    assert payload["error"]

    host, port = server.server_address
    status, raw, _content_type = _request(
        server,
        "GET",
        "/api/cases",
        headers={"Host": "evil.example"},
    )
    assert status == 403
    status, raw, _content_type = _request(
        server,
        "GET",
        "/api/cases",
        headers={"Host": f"{host}:{port}", "Origin": "http://evil.example"},
    )
    assert status == 403


def _citation(
    document_name: str,
    passage: str,
    *,
    verified: bool,
    storage: str,
) -> VerifiedCitation:
    return VerifiedCitation(
        document_id="doc-1" if verified else "doc-2",
        document_name=document_name,
        page_number=2,
        quoted_passage=passage,
        matched_passage=passage if verified else "",
        citation_key="DOC:doc|PAGE:2",
        verification_status="verified" if verified else "rejected",
        issues=(),
        storage_location=storage,
        file_type="pdf",
    )


def _finding(
    finding_id: str,
    section_id: str,
    sentence: str,
    *,
    status: str,
    label: str,
    documented: bool,
    citations: tuple[VerifiedCitation, ...] = (),
) -> WorkspaceFinding:
    return WorkspaceFinding(
        finding_id=finding_id,
        section_id=section_id,
        ai_description=sentence,
        epistemic_status=status,
        presentation_label=label,
        is_documented_fact=documented,
        origin_label="",
        subcategory="",
        citations=citations,
        issues=(),
    )


def test_brief_status_words() -> None:
    documented = _finding(
        "d", "facts", "A documented sentence.",
        status="documented_fact", label="Documented fact", documented=True,
    )
    inference = _finding(
        "i", "facts", "An inference.",
        status="inference", label="Inference (sourced)", documented=False,
    )
    uncertainty = _finding(
        "u", "gaps", "A gap.",
        status="uncertainty", label="Uncertainty / evidentiary gap", documented=False,
    )
    unverified = _finding(
        "x", "facts", "An unverified sentence.",
        status="documented_fact",
        label="Unverified — do not treat as documented fact",
        documented=False,
    )
    assert brief_status_word(documented) == "documented"
    assert brief_status_word(inference) == "inference"
    assert brief_status_word(uncertainty) == "uncertainty"
    assert brief_status_word(unverified) == "unverified"


def test_brief_shows_one_section_and_verified_passage(desk_http) -> None:
    server, desk = desk_http
    case_id = _json(server, "POST", "/api/cases", {"name": "Brief case"})[1]["case"]["id"]
    empty = _json(server, "GET", f"/api/cases/{case_id}/brief")[1]
    assert empty["section"] == "facts"
    assert [item["title"] for item in empty["sections"]] == [
        "Facts",
        "Timeline",
        "Contradictions",
        "Gaps",
    ]
    assert empty["rows"] == []
    assert empty["issues"] == []
    assert empty["notes"] == []
    assert all(item["count"] == 0 for item in empty["sections"])

    verified = _citation(
        "affidavit.pdf",
        "The defendant arrived at 9:00 a.m.",
        verified=True,
        storage="/secret/affidavit.pdf",
    )
    rejected = _citation(
        "letter.pdf",
        "SECRET UNVERIFIED QUOTE",
        verified=False,
        storage="/secret/letter.pdf",
    )
    save_case_workspace(
        desk.database,
        CaseWorkspace(
            case_id=case_id,
            case_name="Brief case",
            sections={
                "facts": [
                    _finding(
                        "f1",
                        "facts",
                        "The defendant arrived at 9:00 a.m.",
                        status="documented_fact",
                        label="Documented fact",
                        documented=True,
                        citations=(verified,),
                    ),
                    _finding(
                        "f2",
                        "facts",
                        "The letter proves notice.",
                        status="documented_fact",
                        label="Unverified — do not treat as documented fact",
                        documented=False,
                        citations=(rejected,),
                    ),
                ],
                "timeline": [
                    _finding(
                        "t1",
                        "timeline",
                        "Arrival was at 9:00 a.m.",
                        status="documented_fact",
                        label="Documented fact",
                        documented=True,
                        citations=(verified,),
                    )
                ],
                "contradictions": [],
                "gaps": [
                    _finding(
                        "g1",
                        "gaps",
                        "Departure time is missing.",
                        status="uncertainty",
                        label="Uncertainty / evidentiary gap",
                        documented=False,
                    )
                ],
            },
            issues=["Find key facts timed out and was skipped."],
            unsupported_items=["No dated events were found in the two files."],
        ),
    )

    status, facts = _json(server, "GET", f"/api/cases/{case_id}/brief?section=facts")
    assert status == 200
    assert facts["section"] == "facts"
    assert [row["sentence"] for row in facts["rows"]] == [
        "The defendant arrived at 9:00 a.m.",
        "The letter proves notice.",
    ]
    assert facts["rows"][0]["status"] == "documented"
    assert facts["rows"][0]["source"] == "affidavit.pdf"
    assert facts["rows"][0]["passages"] == [
        {
            "source": "affidavit.pdf",
            "passage": "The defendant arrived at 9:00 a.m.",
            "document_id": "doc-1",
            "page": 2,
        }
    ]
    assert facts["rows"][1]["status"] == "unverified"
    assert facts["rows"][1]["source"] == "letter.pdf"
    assert facts["rows"][1]["passages"] == []
    assert facts["issues"] == ["Find key facts timed out and was skipped."]
    assert facts["notes"] == ["No dated events were found in the two files."]
    assert facts["sections"][0]["count"] == 2
    assert facts["sections"][1]["count"] == 1
    assert facts["sections"][3]["count"] == 1
    encoded = json.dumps(facts)
    assert "SECRET UNVERIFIED QUOTE" not in encoded
    assert "/secret/" not in encoded
    assert "storage_location" not in encoded
    assert "Arrival was at 9:00 a.m." not in encoded

    status, timeline = _json(server, "GET", f"/api/cases/{case_id}/brief?section=timeline")
    assert status == 200
    assert [row["sentence"] for row in timeline["rows"]] == ["Arrival was at 9:00 a.m."]
    assert timeline["rows"][0]["status"] == "documented"

    status, gaps = _json(server, "GET", f"/api/cases/{case_id}/brief?section=gaps")
    assert status == 200
    assert gaps["rows"][0]["status"] == "uncertainty"
    assert gaps["rows"][0]["source"] == ""
    assert gaps["rows"][0]["passages"] == []

    status, rejected_section = _json(server, "GET", f"/api/cases/{case_id}/brief?section=setup")
    assert status == 400
    status, missing = _json(server, "GET", "/api/cases/999/brief")
    assert status == 404


def test_rejects_oversized_upload(tmp_path: Path) -> None:
    server, _desk, thread = _start(tmp_path, max_upload_bytes=64)
    try:
        case_id = _json(server, "POST", "/api/cases", {"name": "Big"})[1]["case"]["id"]
        status, payload = _upload(server, case_id, "big.txt", b"x" * 20000)
        assert status == 413
        assert "size" in payload["error"].lower()
        assert _json(server, "GET", f"/api/cases/{case_id}/files")[1]["files"] == []
    finally:
        _stop(server, thread)


def _analysis_body(function_id: str) -> dict:
    if function_id == "identify":
        return {
            "facts": [
                {
                    "text": "The light was red.",
                    "epistemic_status": "uncertainty",
                    "citations": [],
                }
            ],
            "dates": [],
            "events": [],
            "people": [],
            "statements": [],
            "unsupported_or_insufficient": [],
        }
    if function_id == "timeline":
        return {
            "timeline": [
                {
                    "date_or_sequence": "March 3",
                    "event": "The signal was described.",
                    "epistemic_status": "uncertainty",
                    "citations": [],
                }
            ],
            "unsupported_or_insufficient": [],
        }
    if function_id == "contradictions":
        return {
            "contradictions": [
                {
                    "description": "The accounts differ.",
                    "epistemic_status": "inference",
                    "sides": [
                        {"claim": "Red", "citations": []},
                        {"claim": "Green", "citations": []},
                    ],
                }
            ],
            "unsupported_or_insufficient": [],
        }
    return {
        "gaps": [
            {
                "description": "The speed is missing.",
                "gap_type": "missing_information",
                "epistemic_status": "uncertainty",
                "related_citations": [],
            }
        ],
        "unsupported_or_insufficient": [],
    }


class _FakeOllama:
    def __init__(self, *, connected: bool = True, behavior: dict | None = None) -> None:
        self.connected = connected
        self.behavior = behavior or {}
        self.prompts: list[str] = []
        self.models_used: list[str] = []

    def connection_status(self) -> OllamaConnectionStatus:
        return OllamaConnectionStatus(
            connected=self.connected,
            host="http://127.0.0.1:11434",
            version="test",
            models=("gemma4:12b", "qwen2.5:7b") if self.connected else tuple(),
            message="Connected" if self.connected else "Ollama is unavailable.",
        )

    def generate(self, model, prompt, temperature=0.0, cancel_check=None, progress_callback=None):
        self.prompts.append(prompt)
        self.models_used.append(model)
        if prompt.startswith("Rank these findings"):
            ids = [line[4:].strip() for line in prompt.splitlines() if line.startswith("ID: ")]
            assignments = [
                {"id": finding_id, "category": "Main points", "order": index, "highlight": index <= 5}
                for index, finding_id in enumerate(ids, start=1)
            ]
            return OllamaResult(
                model=model,
                response=json.dumps({"categories": ["Main points"], "assignments": assignments}),
            )
        if "Find key facts" in prompt:
            key = "identify"
        elif "Build timeline" in prompt:
            key = "timeline"
        elif "Find contradictions" in prompt:
            key = "contradictions"
        elif "Find gaps" in prompt:
            key = "gaps"
        else:
            raise AssertionError("unexpected analysis prompt")
        action = self.behavior.get(key, "ok")
        if action == "timeout":
            raise OllamaTimeoutError("slow")
        if action == "error":
            raise OllamaError("model stopped")
        if action == "invalid":
            return OllamaResult(model=model, response="not json")
        return OllamaResult(model=model, response=json.dumps(_analysis_body(key)))


class _CitingOllama(_FakeOllama):
    """Key facts cite the uploaded memo. Other stages use the shared fixtures."""

    def __init__(self) -> None:
        super().__init__()
        self.document_id = ""

    def generate(self, model, prompt, temperature=0.0, cancel_check=None, progress_callback=None):
        if "Find key facts" in prompt and self.document_id:
            self.prompts.append(prompt)
            self.models_used.append(model)
            body = _analysis_body("identify")
            body["facts"][0]["epistemic_status"] = "documented_fact"
            body["facts"][0]["citations"] = [
                {
                    "document_id": self.document_id,
                    "document_name": "memo.txt",
                    "page_number": None,
                    "quoted_passage": "The light was red at the intersection.",
                }
            ]
            return OllamaResult(model=model, response=json.dumps(body))
        return super().generate(model, prompt, temperature, cancel_check, progress_callback)


def _mixed_case(server, desk) -> int:
    case_id = _json(server, "POST", "/api/cases", {"name": "Analyze"})[1]["case"]["id"]
    assert _upload(server, case_id, "memo.txt", b"The light was red at the intersection.\n")[0] == 201
    assert _upload(server, case_id, "blank.txt", b"   \n")[0] == 201
    scan_id = _upload(server, case_id, "scan.txt", b"page text\n")[1]["file"]["id"]
    desk.database.replace_extracted_text(
        scan_id,
        case_id,
        [(1, "page 1", "OCR SECRET", True)],
        status="needs_ocr",
        error="ocr",
    )
    partial_id = _upload(server, case_id, "partial.txt", b"usable partial sentence\n")[1]["file"]["id"]
    desk.database.replace_extracted_text(
        partial_id,
        case_id,
        [
            (1, "page 1", "usable partial sentence", False),
            (2, "page 2", "OCR PAGE SECRET", True),
        ],
        status="partial",
        error="partial",
    )
    desk.database.add_document(
        Document(
            id="22222222-2222-2222-2222-222222222222",
            case_id=case_id,
            original_filename="queued.txt",
            file_type="txt",
            file_size=4,
            storage_location=str(desk.settings.documents_dir / "secret-queued-path.txt"),
            uploaded_at="2026-12-04T00:00:00+00:00",
            processing_status="stored",
            sha256="b" * 64,
            extraction_status="pending",
        )
    )
    return case_id


def _finish_analysis(server, case_id: int, model: str = "qwen2.5:7b") -> dict:
    status, started = _json(
        server,
        "POST",
        f"/api/cases/{case_id}/analyze",
        {"model": model},
    )
    assert status == 200
    assert started["started"] is True
    outcome = None
    for _ in range(200):
        status, activity = _json(server, "GET", f"/api/cases/{case_id}/activity")
        assert status == 200
        if not activity["running"] and "outcome" in activity:
            outcome = activity["outcome"]
            break
        threading.Event().wait(0.02)
    assert outcome is not None
    assert outcome["error"] == ""
    return outcome


def test_analyze_runs_full_analysis_and_saves_included_files(desk_http) -> None:
    server, desk = desk_http
    fake = _FakeOllama()
    desk._ollama = fake
    case_id = _mixed_case(server, desk)

    status, preview = _json(server, "GET", f"/api/cases/{case_id}/analyze")
    assert status == 200
    assert preview["connected"] is True
    assert preview["models"] == ["gemma4:12b", "qwen2.5:7b"]
    assert preview["default_model"] == "qwen2.5:7b"
    included_names = [
        item["name"]
        for item in _json(server, "GET", f"/api/cases/{case_id}/files")[1]["files"]
        if item["name"] in {"partial.txt", "memo.txt"}
    ]
    assert preview["included"] == included_names
    assert preview["message"] == ""
    encoded = json.dumps(preview)
    assert "secret-queued-path" not in encoded
    assert "storage_location" not in encoded
    assert str(desk.settings.documents_dir) not in encoded

    result = _finish_analysis(server, case_id)
    assert result["included"] == included_names
    assert result["model"] == "qwen2.5:7b"
    assert result["issues"] == []
    assert fake.models_used == ["qwen2.5:7b"] * 4
    assert not any(prompt.startswith("Rank these findings") for prompt in fake.prompts)
    timeline_prompt = next(prompt for prompt in fake.prompts if "Build timeline" in prompt)
    assert "EVIDENCE:" in timeline_prompt
    assert "FINDINGS ALREADY EXTRACTED" not in timeline_prompt
    sent = "\n".join(fake.prompts)
    assert "usable partial sentence" in sent
    assert "The light was red at the intersection." in sent
    assert "OCR SECRET" not in sent
    assert "OCR PAGE SECRET" not in sent
    assert "secret-queued-path" not in sent
    assert str(desk.settings.documents_dir) not in json.dumps(result)

    facts = _json(server, "GET", f"/api/cases/{case_id}/brief?section=facts")[1]
    assert [row["sentence"] for row in facts["rows"]] == ["The light was red."]
    assert facts["rows"][0]["finding_type"] == "fact"
    assert facts["rows"][0]["review_state"] == "new"
    kept = _json(
        server,
        "POST",
        f"/api/cases/{case_id}/findings/{facts['rows'][0]['id']}/review",
        {"state": "kept"},
    )
    assert kept[0] == 200
    assert kept[1]["review_state"] == "kept"
    assert _json(server, "GET", f"/api/cases/{case_id}/brief?section=facts")[1]["rows"][0]["review_state"] == "kept"
    assert facts["review"] is None
    assert facts["ranking"]["state"] == "not_run"
    assert facts["analyzed_at"]
    timeline = _json(server, "GET", f"/api/cases/{case_id}/brief?section=timeline")[1]
    assert [row["sentence"] for row in timeline["rows"]] == ["March 3: The signal was described."]
    assert timeline["rows"][0]["when"] == "March 3"
    contradictions = _json(server, "GET", f"/api/cases/{case_id}/brief?section=contradictions")[1]
    assert contradictions["rows"][0]["sentence"].startswith("The accounts differ.")
    assert [side["claim"] for side in contradictions["rows"][0]["sides"]] == ["Red", "Green"]
    assert contradictions["review"] is None
    gaps = _json(server, "GET", f"/api/cases/{case_id}/brief?section=gaps")[1]
    assert [row["sentence"] for row in gaps["rows"]] == ["The speed is missing."]

    saved = load_case_workspace(desk.database, case_id, "Analyze")
    assert saved.source_function_ids == ["identify", "timeline", "gaps", "contradictions"]


def test_analyze_records_skips_and_keeps_the_rest(desk_http) -> None:
    server, desk = desk_http
    fake = _FakeOllama(
        behavior={"identify": "invalid", "contradictions": "timeout", "gaps": "error"}
    )
    desk._ollama = fake
    case_id = _json(server, "POST", "/api/cases", {"name": "Partial run"})[1]["case"]["id"]
    assert _upload(server, case_id, "memo.txt", b"The light was red at the intersection.\n")[0] == 201

    result = _finish_analysis(server, case_id)
    assert result["included"] == ["memo.txt"]
    assert result["issues"] == [
        "Find key facts failed validation.",
        "Find gaps failed: model stopped",
        "Find contradictions timed out and was skipped.",
    ]
    timeline = _json(server, "GET", f"/api/cases/{case_id}/brief?section=timeline")[1]
    assert [row["sentence"] for row in timeline["rows"]] == ["March 3: The signal was described."]
    facts = _json(server, "GET", f"/api/cases/{case_id}/brief?section=facts")[1]
    assert facts["rows"] == []
    assert facts["issues"] == result["issues"]
    saved = load_case_workspace(desk.database, case_id, "Partial run")
    assert saved.issues == result["issues"]


def test_a_new_analysis_drops_an_old_timeout(desk_http) -> None:
    server, desk = desk_http
    fake = _FakeOllama(behavior={"identify": "timeout"})
    desk._ollama = fake
    case_id = _json(server, "POST", "/api/cases", {"name": "Retry"})[1]["case"]["id"]
    assert _upload(server, case_id, "memo.txt", b"The light was red at the intersection.\n")[0] == 201
    first = _finish_analysis(server, case_id)
    assert "Find key facts timed out and was skipped." in first["issues"]
    fake.behavior = {}
    second = _finish_analysis(server, case_id)
    assert second["issues"] == []
    facts = _json(server, "GET", f"/api/cases/{case_id}/brief?section=facts")[1]
    assert facts["issues"] == []
    assert facts["rows"][0]["sentence"] == "The light was red."
    timeline = _json(server, "GET", f"/api/cases/{case_id}/brief?section=timeline")[1]
    assert timeline["issues"] == []


def test_activity_percent_tracks_steps() -> None:
    assert activity_percent({"phase": "starting", "index": 1, "total": 4, "received": 0}) == 1
    writing = activity_percent({"phase": "writing", "index": 1, "total": 4, "received": 1800})
    assert 20 <= writing < 30
    assert activity_percent({"phase": "checking", "index": 2, "total": 4, "received": 10}) == 48
    assert activity_percent({"phase": "saving", "index": 4, "total": 4, "received": 0}) == 100
    answer = activity_percent({"phase": "writing", "index": 1, "total": 1, "received": 900})
    assert 50 <= answer < 70


def test_activity_is_idle_until_a_run_starts(desk_http) -> None:
    server, _desk = desk_http
    case_id = _json(server, "POST", "/api/cases", {"name": "Idle"})[1]["case"]["id"]
    status, idle = _json(server, "GET", f"/api/cases/{case_id}/activity")
    assert status == 200
    assert idle == {"running": False}
    status, missing = _json(server, "GET", "/api/cases/999/activity")
    assert status == 404


def test_activity_reports_the_step_while_analysis_runs(desk_http) -> None:
    server, desk = desk_http
    started = threading.Event()
    release = threading.Event()

    class Slow(_FakeOllama):
        def generate(self, model, prompt, temperature=0.0, cancel_check=None, progress_callback=None):
            if progress_callback:
                progress_callback("The model has started writing this step.")
            started.set()
            assert release.wait(5)
            return super().generate(model, prompt, temperature, cancel_check, None)

    desk._ollama = Slow()
    case_id = _json(server, "POST", "/api/cases", {"name": "Live"})[1]["case"]["id"]
    assert _upload(server, case_id, "memo.txt", b"The light was red at the intersection.\n")[0] == 201
    holder: dict = {}

    def run() -> None:
        status, payload = _json(
            server,
            "POST",
            f"/api/cases/{case_id}/analyze",
            {"model": "qwen2.5:7b"},
        )
        holder["status"] = status
        holder["payload"] = payload

    thread = threading.Thread(target=run)
    thread.start()
    try:
        assert started.wait(5)
        thread.join(5)
        assert holder["status"] == 200
        assert holder["payload"]["started"] is True
        status, activity = _json(server, "GET", f"/api/cases/{case_id}/activity")
        assert status == 200
        assert activity["running"] is True
        assert activity["kind"] == "analysis"
        assert activity["label"] == "Find key facts"
        assert activity["phase"] == "writing"
        assert activity["index"] == 1
        assert activity["total"] == 4
        assert activity["received"] > 0
        assert 1 <= activity["percent"] < 30
    finally:
        release.set()
    for _ in range(200):
        status, idle = _json(server, "GET", f"/api/cases/{case_id}/activity")
        if not idle["running"]:
            break
        threading.Event().wait(0.02)
    assert idle["running"] is False


def test_analyze_reads_later_parts_of_a_long_file(desk_http) -> None:
    server, desk = desk_http
    fake = _FakeOllama()
    desk._ollama = fake
    case_id = _json(server, "POST", "/api/cases", {"name": "Long"})[1]["case"]["id"]
    text = (
        "START_MARKER_ALPHA\n\n" + ("sentence about the case. " * 1800) + "\n\nEND_MARKER_OMEGA\n"
    ).encode()
    assert len(text) > 40000
    assert _upload(server, case_id, "brief.txt", text)[0] == 201

    result = _finish_analysis(server, case_id)
    assert result["parts"] > 1
    identify = [prompt for prompt in fake.prompts if "Find key facts" in prompt]
    assert len(identify) > 1
    assert any("START_MARKER_ALPHA" in prompt for prompt in identify)
    assert any("END_MARKER_OMEGA" in prompt for prompt in identify)
    assert not any(
        "START_MARKER_ALPHA" in prompt and "END_MARKER_OMEGA" in prompt for prompt in identify
    )
    contradictions = [prompt for prompt in fake.prompts if "Find contradictions" in prompt]
    assert contradictions
    assert "every part" in contradictions[-1]
    assert "Find contradictions" in fake.prompts[-1]
    assert not any(prompt.startswith("Rank these findings") for prompt in fake.prompts)
    facts = _json(server, "GET", f"/api/cases/{case_id}/brief?section=facts")[1]
    assert any("read in" in note for note in facts["notes"])


def test_organize_existing_findings_and_rejects_an_empty_case(desk_http) -> None:
    server, desk = desk_http
    model = _CitingOllama()
    desk._ollama = model
    case_id = _json(server, "POST", "/api/cases", {"name": "Ranked"})[1]["case"]["id"]
    uploaded = _upload(server, case_id, "memo.txt", b"The light was red at the intersection.\n")
    assert uploaded[0] == 201
    model.document_id = uploaded[1]["file"]["id"]
    _finish_analysis(server, case_id)
    before = _json(server, "GET", f"/api/cases/{case_id}/brief?section=facts")[1]
    assert before["ranking"]["state"] == "not_run"
    assert before["review"] is None
    kept = _json(
        server,
        "POST",
        f"/api/cases/{case_id}/findings/{before['rows'][0]['id']}/review",
        {"state": "kept"},
    )
    assert kept[0] == 200
    saved = load_case_workspace(desk.database, case_id, "Ranked").section_items("facts")[0]
    assert saved.citations[0].verification_status == "verified"
    assert saved.citations[0].matched_passage == "The light was red at the intersection."
    citation = (
        saved.finding_id,
        saved.ai_description,
        saved.explanation,
        saved.review_state,
        saved.citations[0].document_id,
        saved.citations[0].page_number,
        saved.citations[0].quoted_passage,
        saved.citations[0].matched_passage,
        saved.citations[0].verification_status,
    )
    assert citation[3] == "kept"
    assert citation[4] == model.document_id
    timeline_prompts = [prompt for prompt in model.prompts if "Build timeline" in prompt]
    gap_prompts = [prompt for prompt in model.prompts if "Find gaps" in prompt]
    assert len(timeline_prompts) == 1
    assert len(gap_prompts) == 1
    assert "FINDINGS ALREADY EXTRACTED" in timeline_prompts[0]
    assert "not a timeline event" in timeline_prompts[0]
    assert "The light was red at the intersection." in timeline_prompts[0]
    assert "does not contain every gap" in gap_prompts[0]
    assert "This is part" not in timeline_prompts[0]
    notes = _json(server, "GET", f"/api/cases/{case_id}/brief?section=facts")[1]["notes"]
    assert any("cited key-fact findings" in note for note in notes)
    model.prompts.clear()
    status, started = _json(
        server,
        "POST",
        f"/api/cases/{case_id}/organize",
        {"model": "qwen2.5:7b"},
    )
    assert status == 200
    assert started["started"] is True
    outcome = None
    for _ in range(200):
        activity = _json(server, "GET", f"/api/cases/{case_id}/activity")[1]
        if not activity["running"] and activity.get("outcome", {}).get("organized"):
            outcome = activity["outcome"]
            break
        threading.Event().wait(0.02)
    assert outcome is not None
    assert outcome["error"] == ""
    assert model.prompts
    assert all(prompt.startswith("Rank these findings") for prompt in model.prompts)
    assert not any("Find key facts" in prompt or "DOCUMENT ID" in prompt for prompt in model.prompts)
    ranked = load_case_workspace(desk.database, case_id, "Ranked").section_items("facts")[0]
    assert (
        ranked.finding_id,
        ranked.ai_description,
        ranked.explanation,
        ranked.review_state,
        ranked.citations[0].document_id,
        ranked.citations[0].page_number,
        ranked.citations[0].quoted_passage,
        ranked.citations[0].matched_passage,
        ranked.citations[0].verification_status,
    ) == citation
    facts = _json(server, "GET", f"/api/cases/{case_id}/brief?section=facts")[1]
    assert facts["ranking"]["state"] == "complete"
    assert facts["review"]["categories"][0]["name"] == "Main points"
    assert facts["rows"][0]["id"] == citation[0]
    assert facts["rows"][0]["review_state"] == "kept"
    timeline = _json(server, "GET", f"/api/cases/{case_id}/brief?section=timeline")[1]
    assert timeline["rows"][0]["sentence"] == "March 3: The signal was described."
    assert timeline["ranking"]["state"] == "complete"

    empty_id = _json(server, "POST", "/api/cases", {"name": "No findings"})[1]["case"]["id"]
    status, rejected = _json(
        server,
        "POST",
        f"/api/cases/{empty_id}/organize",
        {"model": "qwen2.5:7b"},
    )
    assert status == 400


def test_analyze_rejects_unavailable_model_and_empty_case(desk_http) -> None:
    server, desk = desk_http
    fake = _FakeOllama(connected=False)
    desk._ollama = fake
    case_id = _json(server, "POST", "/api/cases", {"name": "Blocked"})[1]["case"]["id"]
    assert _upload(server, case_id, "memo.txt", b"The light was red at the intersection.\n")[0] == 201

    status, preview = _json(server, "GET", f"/api/cases/{case_id}/analyze")
    assert status == 200
    assert preview["connected"] is False
    assert preview["models"] == []
    assert preview["default_model"] == ""
    assert preview["included"] == ["memo.txt"]
    assert "unavailable" in preview["message"].lower()

    status, blocked = _json(
        server,
        "POST",
        f"/api/cases/{case_id}/analyze",
        {"model": "qwen2.5:7b"},
    )
    assert status == 503
    assert blocked["error"]
    assert fake.prompts == []
    assert load_case_workspace(desk.database, case_id, "Blocked").total_findings() == 0

    desk._ollama = _FakeOllama()
    status, missing_model = _json(
        server,
        "POST",
        f"/api/cases/{case_id}/analyze",
        {"model": "not-installed"},
    )
    assert status == 400
    assert missing_model["error"]
    assert desk._ollama.prompts == []

    status, bad_body = _json(server, "POST", f"/api/cases/{case_id}/analyze", {"model": 3})
    assert status == 400

    empty_id = _json(server, "POST", "/api/cases", {"name": "Empty"})[1]["case"]["id"]
    status, empty = _json(
        server,
        "POST",
        f"/api/cases/{empty_id}/analyze",
        {"model": "qwen2.5:7b"},
    )
    assert status == 400
    assert "extracted" in empty["error"].lower()

    desk._analyzing.add(case_id)
    status, busy = _json(
        server,
        "POST",
        f"/api/cases/{case_id}/analyze",
        {"model": "qwen2.5:7b"},
    )
    assert status == 409
    desk._analyzing.discard(case_id)

    status, missing = _json(server, "GET", "/api/cases/999/analyze")
    assert status == 404
    status, method = _json(server, "DELETE", f"/api/cases/{case_id}/analyze")
    assert status == 405


def test_passage_marks_find_exact_quotes() -> None:
    text = "Before. The light was red. After. The light was red."
    assert passage_marks(text, "The light was red.") == [(8, 26), (34, 52)]
    assert passage_marks(text, "not in the page") == []
    assert passage_marks("", "The light was red.") == []
    assert passage_marks(text, "  ") == []


def _pdf_bytes(*pages: str) -> bytes:
    import fitz

    document = fitz.open()
    for text in pages:
        page = document.new_page()
        page.insert_text((72, 72), text)
    payload = document.tobytes()
    document.close()
    return payload


def test_source_reader_shows_pdf_page_and_hides_the_path(desk_http) -> None:
    server, desk = desk_http
    case_id = _json(server, "POST", "/api/cases", {"name": "Reader"})[1]["case"]["id"]
    pdf = _pdf_bytes("The defendant arrived at 9:00 a.m.", "Departure was at noon.")
    status, imported = _upload(server, case_id, "affidavit.pdf", pdf)
    assert status == 201
    assert imported["file"]["status"] == "ready"
    file_id = imported["file"]["id"]

    status, source = _json(server, "GET", f"/api/files/{file_id}/source?page=1")
    assert status == 200
    assert source["name"] == "affidavit.pdf"
    assert source["file_type"] == "pdf"
    assert source["page"] == 1
    assert source["page_count"] == 2
    assert "9:00 a.m." in source["text"]
    assert "noon" not in source["text"]
    encoded = json.dumps(source)
    assert "storage_location" not in encoded
    assert str(desk.settings.documents_dir) not in encoded

    status, second = _json(server, "GET", f"/api/files/{file_id}/source?page=2")
    assert status == 200
    assert "noon" in second["text"]
    assert "9:00 a.m." not in second["text"]

    status, missing_page = _json(server, "GET", f"/api/files/{file_id}/source?page=9")
    assert status == 400
    status, bad_page = _json(server, "GET", f"/api/files/{file_id}/page?page=0")
    assert status == 400

    status, image, content_type = _request(server, "GET", f"/api/files/{file_id}/page?page=1")
    assert status == 200
    assert content_type == "image/png"
    assert image.startswith(b"\x89PNG")
    assert str(desk.settings.documents_dir).encode() not in image

    note = _upload(server, case_id, "note.txt", b"A plain note sentence.\n")[1]["file"]["id"]
    status, text_source = _json(server, "GET", f"/api/files/{note}/source")
    assert status == 200
    assert text_source["page"] is None
    assert text_source["page_count"] is None
    assert text_source["text"] == "A plain note sentence."
    assert str(desk.settings.documents_dir) not in json.dumps(text_source)
    status, no_page, _content_type = _request(server, "GET", f"/api/files/{note}/page?page=1")
    assert status == 404

    status, missing = _json(server, "GET", "/api/files/11111111-1111-1111-1111-111111111111/source")
    assert status == 404
    status, denied = _json(server, "DELETE", f"/api/files/{file_id}/source")
    assert status == 405


def test_ask_saves_a_verified_citation_and_hides_paths(desk_http) -> None:
    server, desk = desk_http
    case_id = _json(server, "POST", "/api/cases", {"name": "Ask"})[1]["case"]["id"]
    desk._ollama = _FakeOllama()
    status, empty = _json(server, "GET", f"/api/cases/{case_id}/ask")
    assert status == 200
    assert empty["messages"] == []
    assert empty["ready"] is False

    status, blocked = _json(
        server,
        "POST",
        f"/api/cases/{case_id}/ask",
        {"question": "What color was the light?", "model": "qwen2.5:7b"},
    )
    assert status == 400
    assert "extracted" in blocked["error"].lower()

    file_id = _upload(
        server,
        case_id,
        "memo.txt",
        b"The light was red at the intersection.\n",
    )[1]["file"]["id"]
    scan_id = _upload(server, case_id, "scan.txt", b"page text\n")[1]["file"]["id"]
    desk.database.replace_extracted_text(
        scan_id,
        case_id,
        [(1, "page 1", "OCR SECRET", True)],
        status="needs_ocr",
        error="ocr",
    )

    class _AskModel:
        def __init__(self) -> None:
            self.prompts: list[str] = []
            self.connected = True

        def connection_status(self) -> OllamaConnectionStatus:
            return OllamaConnectionStatus(
                connected=self.connected,
                host="http://127.0.0.1:11434",
                version="test",
                models=("qwen2.5:7b",) if self.connected else tuple(),
                message="Connected" if self.connected else "Ollama is unavailable.",
            )

        def generate(self, model, prompt, temperature=0.0, cancel_check=None, progress_callback=None):
            self.prompts.append(prompt)
            payload = {
                "answer_summary": "The light was red.",
                "findings": [
                    {
                        "claim": "The light was red at the intersection.",
                        "claim_kind": "quotation",
                        "supporting_passage": "The light was red at the intersection.",
                        "citations": [
                            {
                                "document_id": file_id,
                                "document_name": "memo.txt",
                                "page_number": None,
                                "quoted_passage": "The light was red at the intersection.",
                            }
                        ],
                    },
                    {
                        "claim": "A secret was stated.",
                        "claim_kind": "unsupported",
                        "supporting_passage": "",
                        "citations": [
                            {
                                "document_id": file_id,
                                "document_name": "memo.txt",
                                "page_number": None,
                                "quoted_passage": "SECRET UNVERIFIED QUOTE",
                            }
                        ],
                    },
                ],
                "unsupported_or_insufficient": [],
            }
            return OllamaResult(model=model, response=json.dumps(payload))

    model = _AskModel()
    desk._ollama = model
    status, preview = _json(server, "GET", f"/api/cases/{case_id}/ask")
    assert status == 200
    assert preview["ready"] is True
    assert preview["default_model"] == "qwen2.5:7b"
    assert str(desk.settings.documents_dir) not in json.dumps(preview)

    status, asked = _json(
        server,
        "POST",
        f"/api/cases/{case_id}/ask",
        {"question": "What color was the light?", "model": "qwen2.5:7b"},
    )
    assert status == 200
    assert [item["role"] for item in asked["messages"]] == ["user", "assistant"]
    assert asked["messages"][0]["content"] == "What color was the light?"
    assert asked["messages"][1]["content"] == "The light was red."
    assert asked["messages"][1]["citations"] == [
        {
            "document_id": file_id,
            "source": "memo.txt",
            "page": None,
            "passage": "The light was red at the intersection.",
            "label": "memo.txt (no reliable page mapping)",
        }
    ]
    encoded = json.dumps(asked)
    assert "SECRET UNVERIFIED QUOTE" not in encoded
    assert "storage_location" not in encoded
    assert "OCR SECRET" not in encoded
    assert str(desk.settings.documents_dir) not in encoded
    assert "What color was the light?" in model.prompts[0]
    assert "The light was red at the intersection." in model.prompts[0]
    assert "OCR SECRET" not in model.prompts[0]
    stored = chat_path(desk.settings.data_dir, case_id).read_text(encoding="utf-8")
    assert "storage_location" not in stored
    assert str(desk.settings.documents_dir) not in stored
    assert "SECRET UNVERIFIED QUOTE" not in stored

    status, again = _json(server, "GET", f"/api/cases/{case_id}/ask")
    assert again["messages"][1]["citations"][0]["passage"] == "The light was red at the intersection."

    model.connected = False
    model.prompts.clear()
    status, offline = _json(
        server,
        "POST",
        f"/api/cases/{case_id}/ask",
        {"question": "Ask again?", "model": "qwen2.5:7b"},
    )
    assert status == 503
    assert model.prompts == []
    assert len(load_chat(desk.settings.data_dir, case_id)) == 2

    status, cleared = _json(server, "DELETE", f"/api/cases/{case_id}/ask")
    assert status == 200
    assert cleared["ok"] is True
    assert load_chat(desk.settings.data_dir, case_id) == []
    assert _json(server, "GET", f"/api/cases/{case_id}/ask")[1]["messages"] == []
    status, method = _json(server, "PATCH", f"/api/cases/{case_id}/ask", {"question": "no"})
    assert status == 405


def _stored_citation(
    document_id: str,
    name: str,
    page: int | None,
    passage: str,
    *,
    status: str = "verified",
    quoted: str | None = None,
    issues: tuple[str, ...] = (),
) -> VerifiedCitation:
    page_token = "NONE" if page is None else str(page)
    return VerifiedCitation(
        document_id=document_id,
        document_name=name,
        page_number=page,
        quoted_passage=passage if quoted is None else quoted,
        matched_passage="" if status not in {"verified", "verified_with_warnings"} else passage,
        citation_key=f"DOC:{document_id}|PAGE:{page_token}",
        verification_status=status,
        issues=issues,
        file_type="pdf" if name.endswith(".pdf") else "txt",
    )


def test_evidence_shows_citation_checks_and_saves_human_verification(desk_http) -> None:
    server, desk = desk_http
    case_id = _json(server, "POST", "/api/cases", {"name": "Evidence"})[1]["case"]["id"]
    pdf = _pdf_bytes("The defendant arrived at 9:00 a.m.", "Departure was at noon.")
    affidavit_id = _upload(server, case_id, "affidavit.pdf", pdf)[1]["file"]["id"]
    note_id = _upload(server, case_id, "note.txt", b"A plain note sentence.\n")[1]["file"]["id"]
    affidavit_pages = {
        record.page_number: record.text_content.strip()
        for record in desk.database.list_extracted_text(affidavit_id)
    }
    note_text = desk.database.list_extracted_text(note_id)[0].text_content.strip()
    page_one = affidavit_pages[1]
    page_two = affidavit_pages[2]
    verified = _stored_citation(affidavit_id, "affidavit.pdf", 2, page_two)
    failed = _stored_citation(
        affidavit_id,
        "affidavit.pdf",
        1,
        "",
        status="passage_unverified",
        quoted="This sentence is not on the page.",
        issues=("Quoted passage was not found on the cited page.",),
    )
    no_page = _stored_citation(note_id, "note.txt", None, note_text)
    left = _stored_citation(affidavit_id, "affidavit.pdf", 1, page_one)
    right = _stored_citation(affidavit_id, "affidavit.pdf", 2, page_two)
    save_case_workspace(
        desk.database,
        CaseWorkspace(
            case_id=case_id,
            case_name="Evidence",
            sections={
                "facts": [
                    WorkspaceFinding(
                        finding_id="fact-page",
                        section_id="facts",
                        ai_description="The defendant left at noon.",
                        epistemic_status="documented",
                        presentation_label="Documented fact",
                        is_documented_fact=True,
                        origin_label="Verified evidence",
                        subcategory="",
                        citations=(verified, failed),
                        issues=(),
                    ),
                    WorkspaceFinding(
                        finding_id="fact-note",
                        section_id="facts",
                        ai_description="The note records one sentence.",
                        epistemic_status="documented",
                        presentation_label="Documented fact",
                        is_documented_fact=True,
                        origin_label="Verified evidence",
                        subcategory="",
                        citations=(no_page,),
                        issues=(),
                    ),
                ],
                "contradictions": [
                    WorkspaceFinding(
                        finding_id="conflict-time",
                        section_id="contradictions",
                        ai_description="The accounts differ on the time.",
                        epistemic_status="inference",
                        presentation_label="Inference (sourced)",
                        is_documented_fact=False,
                        origin_label="Sourced inference",
                        subcategory="",
                        citations=(left, right),
                        issues=(),
                        sides=(
                            FindingSide(claim="Arrived in the morning", citations=(left,)),
                            FindingSide(claim="Left at noon", citations=(right,)),
                        ),
                    )
                ],
            },
        ),
    )

    status, evidence = _json(server, "GET", f"/api/cases/{case_id}/evidence")
    assert status == 200
    by_id = {link["id"]: link for link in evidence["links"]}
    fact = by_id["fact-page"]
    assert fact["human_verification"] == ""
    assert [item["verified"] for item in fact["citations"]] == [True, False]
    assert fact["citations"][0]["source"] == "affidavit.pdf"
    assert fact["citations"][0]["page"] == 2
    assert fact["citations"][0]["passage"] == page_two
    assert fact["citations"][1]["verification_status"] == "passage_unverified"
    assert fact["citations"][1]["passage"] == ""
    assert fact["citations"][1]["quoted_passage"] == "This sentence is not on the page."
    assert fact["citations"][1]["issues"]
    note = by_id["fact-note"]
    assert note["citations"][0]["verified"] is True
    assert note["citations"][0]["page"] is None
    assert note["citations"][0]["passage"] == note_text
    conflict = by_id["conflict-time"]
    assert [side["claim"] for side in conflict["sides"]] == ["Arrived in the morning", "Left at noon"]
    assert [side["citations"][0]["page"] for side in conflict["sides"]] == [1, 2]
    assert [side["citations"][0]["index"] for side in conflict["sides"]] == [0, 1]
    assert all(side["citations"][0]["verified"] for side in conflict["sides"])
    encoded = json.dumps(evidence)
    assert "storage_location" not in encoded
    assert str(desk.settings.documents_dir) not in encoded

    brief = _json(server, "GET", f"/api/cases/{case_id}/brief?section=facts")[1]
    brief_fact = next(row for row in brief["rows"] if row["id"] == "fact-page")
    assert "human_verification" not in brief_fact
    assert brief_fact["review_state"] == "new"
    assert [item["passage"] for item in brief_fact["passages"]] == [page_two]
    assert "This sentence is not on the page." not in json.dumps(brief_fact["passages"])

    status, source = _json(server, "GET", f"/api/files/{affidavit_id}/source?page=2")
    assert status == 200
    assert source["page"] == 2
    assert source["file_type"] == "pdf"
    assert page_two in source["text"]
    assert page_one not in source["text"]
    status, image, content_type = _request(server, "GET", f"/api/files/{affidavit_id}/page?page=2")
    assert status == 200
    assert content_type == "image/png"
    assert image.startswith(b"\x89PNG")
    status, note_source = _json(server, "GET", f"/api/files/{note_id}/source")
    assert status == 200
    assert note_source["page"] is None
    assert note_text in note_source["text"]

    status, confirmed = _json(
        server,
        "POST",
        f"/api/cases/{case_id}/findings/fact-page/check",
        {"state": "confirmed"},
    )
    assert status == 200
    assert confirmed == {"id": "fact-page", "human_verification": "confirmed"}
    status, inaccurate = _json(
        server,
        "POST",
        f"/api/cases/{case_id}/findings/conflict-time/check",
        {"state": "inaccurate"},
    )
    assert status == 200
    assert inaccurate["human_verification"] == "inaccurate"
    reloaded = _json(server, "GET", f"/api/cases/{case_id}/evidence")[1]
    reloaded_by_id = {link["id"]: link for link in reloaded["links"]}
    assert reloaded_by_id["fact-page"]["human_verification"] == "confirmed"
    assert reloaded_by_id["conflict-time"]["human_verification"] == "inaccurate"
    assert reloaded_by_id["fact-page"]["citations"][1]["verification_status"] == "passage_unverified"
    stored = load_case_workspace(desk.database, case_id)
    stored_fact = next(item for item in stored.section_items("facts") if item.finding_id == "fact-page")
    assert stored_fact.human_verification == "confirmed"
    assert stored_fact.review_state == "new"
    assert stored_fact.citations[0].verification_status == "verified"
    assert stored_fact.citations[1].verification_status == "passage_unverified"

    status, cleared = _json(
        server,
        "POST",
        f"/api/cases/{case_id}/findings/fact-page/check",
        {"state": ""},
    )
    assert status == 200
    assert cleared["human_verification"] == ""
    assert _json(server, "GET", f"/api/cases/{case_id}/evidence")[1]
    cleared_fact = next(
        link
        for link in _json(server, "GET", f"/api/cases/{case_id}/evidence")[1]["links"]
        if link["id"] == "fact-page"
    )
    assert cleared_fact["human_verification"] == ""
    status, rejected = _json(
        server,
        "POST",
        f"/api/cases/{case_id}/findings/fact-page/check",
        {"state": "kept"},
    )
    assert status == 400
    status, missing = _json(
        server,
        "POST",
        f"/api/cases/{case_id}/findings/missing-id/check",
        {"state": "confirmed"},
    )
    assert status == 404
    status, wrong_method = _json(server, "GET", f"/api/cases/{case_id}/findings/fact-page/check")
    assert status == 405
    assert _json(server, "GET", f"/api/cases/{case_id}/brief?section=facts")[1]["rows"][0]["review_state"] == "new"
