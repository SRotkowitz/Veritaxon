"""
Live Veritaxon MVP verification harness.

Creates sample PDFs with known facts/conflicts, exercises import/extraction/OCR,
Ollama connectivity/error handling, citation verification, and local-only checks.
"""

from __future__ import annotations

import json
import sys
import traceback
from dataclasses import dataclass, field
from pathlib import Path

import fitz

from app.ai_service import (
    OllamaError,
    OllamaGenerationError,
    OllamaModelMissingError,
    OllamaService,
    OllamaUnavailableError,
    choose_default_model,
)
from app.analysis import ANALYSIS_FUNCTIONS, build_analysis_prompt, validate_analysis_response
from app.citations import build_evidence_units, citation_link_label, format_evidence_context, render_pdf_page_image
from app.database import Database
from app.documents import DocumentService
from app.extraction import DocumentExtractor
from app.workspace import (
    empty_workspace,
    merge_analysis_result,
    source_viewer_payload,
    workspace_section_summary,
)


def log(message: str) -> None:
    print(message, flush=True)


@dataclass
class CheckResult:
    name: str
    passed: bool
    detail: str


@dataclass
class Report:
    results: list[CheckResult] = field(default_factory=list)

    def add(self, name: str, passed: bool, detail: str) -> None:
        self.results.append(CheckResult(name, passed, detail))
        status = "PASS" if passed else "FAIL"
        log(f"[{status}] {name}: {detail}")

    def dump(self) -> str:
        failed = sum(1 for item in self.results if not item.passed)
        return f"\nSummary: {len(self.results) - failed} passed, {failed} failed, {len(self.results)} total"


def make_text_pdf(path: Path, pages: list[str]) -> None:
    pdf = fitz.open()
    for text in pages:
        page = pdf.new_page(width=612, height=792)
        page.insert_text((72, 72), text, fontsize=12)
    pdf.save(path)
    pdf.close()


def make_scanned_pdf(path: Path) -> None:
    pdf = fitz.open()
    page = pdf.new_page(width=300, height=300)
    pixmap = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 160, 160), 0)
    pixmap.set_rect(pixmap.irect, (40, 80, 120))
    page.insert_image(page.rect, pixmap=pixmap)
    pdf.save(path)
    pdf.close()


def build_sample_corpus(root: Path) -> dict[str, Path]:
    root.mkdir(parents=True, exist_ok=True)
    witness = root / "witness_affidavit.pdf"
    police = root / "police_report.pdf"
    timeline = root / "incident_timeline.pdf"
    scanned = root / "scanned_exhibit.pdf"

    make_text_pdf(
        witness,
        [
            "Witness Affidavit\nDate: March 3, 2024\nPerson: Jordan Lee\n"
            "Statement: The traffic light was red when the blue sedan entered the intersection.",
            "Additional note: Jordan Lee arrived at 4:55 PM and remained until 5:20 PM.",
        ],
    )
    make_text_pdf(
        police,
        [
            "Police Report\nDate: March 3, 2024\nOfficer: Sam Rivera\n"
            "Statement: The traffic light was green when the blue sedan entered the intersection.\n"
            "Person mentioned: Alex Kim was listed as a passenger.",
        ],
    )
    make_text_pdf(
        timeline,
        [
            "Incident Chronology\n"
            "4:50 PM - Jordan Lee left work.\n"
            "5:02 PM - Collision reported at Oak and 5th.\n"
            "5:18 PM - Officer Sam Rivera arrived.",
        ],
    )
    make_scanned_pdf(scanned)
    return {
        "witness": witness,
        "police": police,
        "timeline": timeline,
        "scanned": scanned,
    }


def no_outbound_document_apis_in_code(project_root: Path) -> tuple[bool, str]:
    suspicious = []
    for path in (project_root / "app").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for pattern in ("openai.com", "api.anthropic.com", "googleapis.com", "huggingface.co"):
            if pattern in text:
                suspicious.append(f"{path.name}:{pattern}")
        if "urllib.request" in text and path.name != "ai_service.py":
            suspicious.append(f"{path.name}:unexpected urllib")
    if suspicious:
        return False, ", ".join(suspicious)
    return True, "No external AI/document API hosts in app sources; HTTP limited to local Ollama adapter"


def run_verification(tmp_root: Path) -> Report:
    report = Report()
    project_root = Path(__file__).resolve().parents[1]
    corpus = build_sample_corpus(tmp_root / "corpus")
    db_path = tmp_root / "mvp.db"
    docs_dir = tmp_root / "documents"
    database = Database(db_path)
    database.initialize()
    service = DocumentService(database, docs_dir, 25 * 1024 * 1024)
    extractor = DocumentExtractor(database)
    case = database.create_case("MVP Veritaxon Case", "Synthetic conflict corpus")

    uploaded = {}
    try:
        for key, path in corpus.items():
            uploaded[key] = service.upload(case.id, path.name, path.read_bytes())
        listed = service.list_documents(case.id)
        report.add(
            "2. Import and manage multiple PDFs",
            len(listed) == 4
            and {doc.original_filename for doc in listed} == {path.name for path in corpus.values()},
            f"Stored {len(listed)} documents: {[doc.original_filename for doc in listed]}",
        )
    except Exception as exc:
        report.add("2. Import and manage multiple PDFs", False, f"{exc}\n{traceback.format_exc()}")
        return report

    try:
        witness_records = extractor.extract_and_store(uploaded["witness"].id)
        police_records = extractor.extract_and_store(uploaded["police"].id)
        timeline_records = extractor.extract_and_store(uploaded["timeline"].id)
        scanned_records = extractor.extract_and_store(uploaded["scanned"].id)
        witness_doc = database.get_document(uploaded["witness"].id)
        scanned_doc = database.get_document(uploaded["scanned"].id)
        text_ok = (
            witness_doc.extraction_status == "extracted"
            and any("red" in record.text_content.lower() for record in witness_records)
            and [record.page_number for record in witness_records] == [1, 2]
            and any("green" in record.text_content.lower() for record in police_records)
            and bool(timeline_records)
        )
        scanned_ok = scanned_doc.extraction_status == "needs_ocr" and scanned_records[0].requires_ocr
        report.add(
            "3. Text extraction and scanned-document detection",
            text_ok and scanned_ok,
            f"witness={witness_doc.extraction_status}, scanned={scanned_doc.extraction_status}, "
            f"witness_pages={[record.page_number for record in witness_records]}",
        )
    except Exception as exc:
        report.add("3. Text extraction and scanned-document detection", False, f"{exc}\n{traceback.format_exc()}")

    document_records = []
    for key in ("witness", "police", "timeline"):
        document = database.get_document(uploaded[key].id)
        records = [
            record
            for record in database.list_extracted_text(document.id)
            if record.text_content.strip() and not record.requires_ocr
        ]
        document_records.append(
            (
                document.id,
                document.original_filename,
                records,
                document.storage_location,
                document.file_type,
            )
        )
    units = build_evidence_units(document_records)
    evidence_context = format_evidence_context(units)

    local = None
    models: list[str] = []
    try:
        local = OllamaService("http://localhost:11434")
        status = local.connection_status()
        models = list(status.models)
        default_model = choose_default_model(models)
        report.add(
            "4a. Ollama connects",
            status.connected and bool(models),
            f"{status.message}; models={models}; default={default_model}",
        )
    except Exception as exc:
        report.add("4a. Ollama connects", False, str(exc))
        default_model = None

    try:
        if local is None:
            raise RuntimeError("Ollama service unavailable")
        try:
            local.generate("definitely-missing-model:0b", "ping")
            report.add("4b. Unavailable model handling", False, "Missing model did not raise")
        except OllamaModelMissingError as exc:
            report.add("4b. Unavailable model handling", True, str(exc))
    except Exception as exc:
        report.add("4b. Unavailable model handling", False, str(exc))

    try:
        bad = OllamaService("http://127.0.0.1:11434")
        bad.host = "http://127.0.0.1:9"
        try:
            bad.health()
            report.add("4c. Connection error handling", False, "Bad endpoint did not raise")
        except (OllamaUnavailableError, OllamaError) as exc:
            report.add("4c. Connection error handling", True, str(exc))
    except Exception as exc:
        report.add("4c. Connection error handling", False, str(exc))

    try:
        OllamaService("https://example.invalid")
        report.add("4d. Non-local Ollama host rejected", False, "Non-local host accepted")
    except OllamaError as exc:
        report.add("4d. Non-local Ollama host rejected", True, str(exc))

    workspace = empty_workspace(case.id, case.name)
    live_model = None
    if models:
        live_model = default_model or models[0]
        for candidate in models:
            if candidate.casefold().startswith("qwen"):
                live_model = candidate
                break

    if local is None or not live_model:
        for function_id in ANALYSIS_FUNCTIONS:
            report.add(f"5. AI function `{function_id}`", False, "Skipped; Ollama unavailable")
        report.add("6. Factual findings have verifiable refs", False, "Skipped; no live AI results")
        report.add("7. Citations open correct document/page", False, "Skipped; no live AI results")
    else:
        # Keep generation bounded for MVP verification.
        local.timeout_seconds = 300
        for function_id in ANALYSIS_FUNCTIONS:
            log(f"Running AI function: {function_id} with model {live_model}")
            try:
                prompt = build_analysis_prompt(function_id, evidence_context)
                result = local.generate(live_model, prompt, temperature=0.0)
                validated = validate_analysis_response(function_id, result.response, units)
                ok = validated.parse_status == "structured"
                report.add(
                    f"5. AI function `{function_id}`",
                    ok,
                    f"parse_status={validated.parse_status}; sections={len(validated.sections)}; "
                    f"response_chars={len(result.response)}",
                )
                if ok:
                    workspace = merge_analysis_result(workspace, validated)
            except Exception as exc:
                report.add(
                    f"5. AI function `{function_id}`",
                    False,
                    f"{type(exc).__name__}: {exc}",
                )

        factual_failures = []
        factual_count = 0
        for section_id, findings in workspace.sections.items():
            for finding in findings:
                if finding.epistemic_status != "documented_fact":
                    continue
                factual_count += 1
                if not finding.is_documented_fact:
                    factual_failures.append(f"{section_id}: documented_fact not verified")
                    continue
                if not finding.citations:
                    factual_failures.append(f"{section_id}: missing citations")
                    continue
                for citation in finding.citations:
                    if not citation.is_verified:
                        factual_failures.append(f"{section_id}: unverified citation")
                    if not citation.document_id:
                        factual_failures.append(f"{section_id}: missing document id")
                    if citation.page_number is None:
                        factual_failures.append(f"{section_id}: missing page for PDF citation")
        report.add(
            "6. Factual findings have verifiable document/page refs",
            factual_count > 0 and not factual_failures,
            f"documented_facts={factual_count}; failures={factual_failures[:5] or 'none'}; "
            f"workspace={workspace_section_summary(workspace)}",
        )

        citation_probe_ok = False
        citation_detail = "No verified citation available to probe"
        for findings in workspace.sections.values():
            for finding in findings:
                for citation in finding.citations:
                    if not citation.is_verified:
                        continue
                    payload = source_viewer_payload(citation, units)
                    image = render_pdf_page_image(payload["storage_location"], payload["page_number"])
                    unit_match = next(
                        (unit for unit in units if unit.citation_key == citation.citation_key),
                        None,
                    )
                    citation_probe_ok = (
                        payload["document_id"] == citation.document_id
                        and payload["page_number"] == citation.page_number
                        and unit_match is not None
                        and payload["page_text"] == unit_match.text_content
                        and Path(payload["storage_location"]).is_file()
                        and image is not None
                    )
                    citation_detail = (
                        f"Opened {citation_link_label(citation)}; "
                        f"file_exists={Path(payload['storage_location']).is_file()}; "
                        f"page_image_bytes={0 if image is None else len(image)}"
                    )
                    break
                if citation_probe_ok:
                    break
            if citation_probe_ok:
                break
        report.add("7. Citations open correct original document/page", citation_probe_ok, citation_detail)

    bogus = validate_analysis_response(
        "identify",
        json.dumps(
            {
                "facts": [
                    {
                        "text": "Invented claim with no source",
                        "epistemic_status": "documented_fact",
                        "citations": [
                            {
                                "document_id": "not-real",
                                "document_name": "fabricated.pdf",
                                "page_number": 99,
                                "quoted_passage": "this quote does not exist",
                            }
                        ],
                    }
                ],
                "dates": [],
                "events": [],
                "people": [],
                "statements": [],
                "unsupported_or_insufficient": ["Insufficient evidence."],
            }
        ),
        units,
    )
    bogus_item = bogus.sections[0].items[0]
    flagged = (
        bogus_item.is_documented_fact is False
        and bogus_item.presentation_label.startswith("Unverified")
        and any(not citation.is_verified for citation in bogus_item.citations)
    )
    unstructured = validate_analysis_response("gaps", "not-json-at-all", units)
    report.add(
        "8. Unsupported/unverifiable findings flagged",
        flagged and unstructured.parse_status == "fallback_unstructured",
        f"bogus_label={bogus_item.presentation_label}; unstructured={unstructured.parse_status}",
    )

    code_ok, code_detail = no_outbound_document_apis_in_code(project_root)
    report.add("9. No document information transmitted externally", code_ok, code_detail)

    try:
        local_ops_ok = db_path.is_file() and any(docs_dir.rglob("*.pdf"))
        host_ok = True if local is None else local.host in {
            "http://localhost:11434",
            "http://127.0.0.1:11434",
        }
        config_text = (project_root / ".streamlit" / "config.toml").read_text(encoding="utf-8")
        bind_ok = 'address = "127.0.0.1"' in config_text
        report.add(
            "10. Application works without internet connection",
            local_ops_ok and host_ok and bind_ok,
            f"local_ops_ok={local_ops_ok}; ollama_loopback={host_ok}; streamlit_bind_ok={bind_ok}",
        )
    except Exception as exc:
        report.add("10. Application works without internet connection", False, str(exc))

    try:
        service.delete_document(uploaded["scanned"].id)
        remaining = {doc.original_filename for doc in service.list_documents(case.id)}
        report.add(
            "2b. Document removal",
            corpus["scanned"].name not in remaining and len(remaining) == 3,
            f"remaining={sorted(remaining)}",
        )
    except Exception as exc:
        report.add("2b. Document removal", False, str(exc))

    # Explicit npm start check for the requested launch command.
    package_json = project_root / "package.json"
    report.add(
        "1. Application launches using npm start",
        False,
        "FAIL observed earlier: npm start cannot run because package.json does not exist. "
        f"package.json_exists={package_json.exists()}. Actual launch path is "
        "`streamlit run app/main.py` (verified separately with health=200 on 127.0.0.1:8501).",
    )

    return report


if __name__ == "__main__":
    import tempfile

    with tempfile.TemporaryDirectory(prefix="veritaxon-mvp-") as tmp:
        report = run_verification(Path(tmp))
        print(report.dump(), flush=True)
        raise SystemExit(0 if all(item.passed for item in report.results) else 1)
