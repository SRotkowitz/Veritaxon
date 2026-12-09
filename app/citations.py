from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import fitz


CLAIM_KINDS = (
    "quotation",
    "summary",
    "interpretation",
    "timeline_event",
    "conflict",
    "unsupported",
)

MIN_PASSAGE_CHARS = 8


@dataclass(frozen=True)
class EvidenceUnit:
    document_id: str
    document_name: str
    page_number: int | None
    source_label: str
    text_content: str
    citation_key: str
    storage_location: str = ""
    file_type: str = ""


@dataclass(frozen=True)
class VerifiedCitation:
    document_id: str
    document_name: str
    page_number: int | None
    quoted_passage: str
    matched_passage: str
    citation_key: str
    verification_status: str
    issues: tuple[str, ...]
    storage_location: str = ""
    file_type: str = ""

    @property
    def is_verified(self) -> bool:
        return self.verification_status in {"verified", "verified_with_warnings"}


@dataclass(frozen=True)
class VerifiedFinding:
    claim: str
    claim_kind: str
    supporting_passage: str
    citations: tuple[VerifiedCitation, ...]
    issues: tuple[str, ...]
    presentation_label: str
    is_verified_fact: bool


@dataclass(frozen=True)
class VerifiedAnalysis:
    answer_summary: str
    findings: tuple[VerifiedFinding, ...]
    unsupported_items: tuple[str, ...]
    raw_response: str
    parse_status: str
    issues: tuple[str, ...]


def citation_key_for(document_id: str, page_number: int | None) -> str:
    page_token = "NONE" if page_number is None else str(page_number)
    return f"DOC:{document_id}|PAGE:{page_token}"


def normalize_passage(text: str) -> str:
    return " ".join(str(text).split()).casefold()


def build_evidence_units(
    document_records: list[tuple[str, str, list, str, str]],
) -> list[EvidenceUnit]:
    """
    document_records items:
      (document_id, document_name, text_records, storage_location, file_type)
    """
    units: list[EvidenceUnit] = []
    for document_id, document_name, text_records, storage_location, file_type in document_records:
        for record in text_records:
            if hasattr(record, "page_number"):
                page_number = record.page_number
                source_label = record.source_label
                text = record.text_content
                requires_ocr = bool(getattr(record, "requires_ocr", False))
            else:
                page_number = record[0] if isinstance(record, tuple) else None
                source_label = record[1] if isinstance(record, tuple) else "Source"
                text = record[2] if isinstance(record, tuple) else str(record)
                requires_ocr = bool(record[3]) if isinstance(record, tuple) and len(record) > 3 else False

            if requires_ocr or not str(text).strip():
                continue

            units.append(
                EvidenceUnit(
                    document_id=str(document_id),
                    document_name=str(document_name),
                    page_number=page_number if page_number is None else int(page_number),
                    source_label=str(source_label),
                    text_content=str(text).strip(),
                    citation_key=citation_key_for(str(document_id), None if page_number is None else int(page_number)),
                    storage_location=str(storage_location),
                    file_type=str(file_type),
                )
            )
    return units


def build_evidence_registry(units: list[EvidenceUnit]) -> dict[str, EvidenceUnit]:
    return {unit.citation_key: unit for unit in units}


def format_evidence_context(units: list[EvidenceUnit], max_chars: int | None = 12000) -> str:
    if not units:
        return "[No extracted document evidence supplied]"

    limit = max_chars if isinstance(max_chars, int) and max_chars > 0 else 10**12
    sections: list[str] = []
    remaining = limit
    current_document_id = None
    section_lines: list[str] = []

    def flush() -> None:
        nonlocal section_lines
        if section_lines:
            sections.append("\n\n".join(section_lines))
            section_lines = []

    for unit in units:
        if remaining <= 0:
            break
        if unit.document_id != current_document_id:
            flush()
            current_document_id = unit.document_id
            header = (
                f"DOCUMENT: {unit.document_name}\n"
                f"DOCUMENT ID: {unit.document_id}"
            )
            section_lines = [header]
            remaining -= len(header)

        if unit.page_number is None:
            location = "NO RELIABLE PAGE MAPPING"
        else:
            location = f"PAGE {unit.page_number}"

        block = (
            f"CITATION KEY: {unit.citation_key}\n"
            f"SOURCE: {unit.source_label}\n"
            f"LOCATION: {location}\n"
            f"EXACT TEXT:\n{unit.text_content}"
        )
        if len(block) > remaining:
            block = block[:remaining]
        section_lines.append(block)
        remaining -= len(block)

    flush()
    if not sections:
        return "[No extracted document evidence supplied]"

    context = "\n\n====================\n\n".join(sections)
    truncation_marker = "\n\n[Evidence context truncated to the configured character limit]"
    if max_chars is not None and remaining <= 0:
        available = max(0, limit - len(truncation_marker))
        return context[:available] + truncation_marker
    return context


_PART_OVERLAP_CHARS = 400


def _with_text(unit: EvidenceUnit, text: str) -> EvidenceUnit:
    return replace(unit, text_content=text)


def _split_text(text: str, budget: int, overlap: int) -> list[str]:
    """Split text on paragraph boundaries. Later pieces repeat a short tail."""
    if len(text) <= budget:
        return [text]
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
    if len(paragraphs) <= 1:
        paragraphs = [part.strip() for part in text.split("\n") if part.strip()] or [text]
    pieces: list[str] = []
    current = ""

    def flush() -> None:
        nonlocal current
        if current.strip():
            pieces.append(current.strip())
        current = ""

    for paragraph in paragraphs:
        if len(paragraph) > budget:
            flush()
            start = 0
            while start < len(paragraph):
                end = min(len(paragraph), start + budget)
                chunk = paragraph[start:end].strip()
                if chunk:
                    pieces.append(chunk)
                if end >= len(paragraph):
                    break
                next_start = end - overlap
                start = end if next_start <= start else next_start
            continue
        candidate = f"{current}\n\n{paragraph}".strip() if current else paragraph
        if len(candidate) <= budget:
            current = candidate
            continue
        tail = current[-overlap:].strip() if current else ""
        flush()
        current = f"{tail}\n\n{paragraph}".strip() if tail else paragraph
        if len(current) > budget:
            current = paragraph
    flush()
    return pieces or [text[:budget]]


def _split_evidence_unit(unit: EvidenceUnit, max_chars: int) -> list[EvidenceUnit]:
    if len(format_evidence_context([unit], max_chars=None)) <= max_chars:
        return [unit]
    chrome = len(format_evidence_context([_with_text(unit, "")], max_chars=None))
    budget = max(200, max_chars - chrome)
    overlap = min(_PART_OVERLAP_CHARS, max(0, budget // 5))
    parts: list[EvidenceUnit] = []
    for text in _split_text(unit.text_content, budget, overlap):
        piece = _with_text(unit, text)
        while (
            len(format_evidence_context([piece], max_chars=None)) > max_chars
            and len(piece.text_content) > 200
        ):
            piece = _with_text(unit, piece.text_content[: int(len(piece.text_content) * 0.9)].rstrip())
        if piece.text_content.strip():
            parts.append(piece)
    return parts or [unit]


def evidence_batches(units: list[EvidenceUnit], max_chars: int = 12000) -> list[list[EvidenceUnit]]:
    """Group evidence into parts that each fit in one model call."""
    if max_chars < 500:
        max_chars = 500
    pieces: list[EvidenceUnit] = []
    for unit in units:
        pieces.extend(_split_evidence_unit(unit, max_chars))
    if not pieces:
        return []
    batches: list[list[EvidenceUnit]] = []
    current: list[EvidenceUnit] = []
    for piece in pieces:
        trial = current + [piece]
        if current and len(format_evidence_context(trial, max_chars=None)) > max_chars:
            batches.append(current)
            current = [piece]
        else:
            current.append(piece)
    if current:
        batches.append(current)
    return batches


def build_citation_prompt(question: str, evidence_context: str) -> str:
    clean_question = question.strip()
    if not clean_question:
        raise ValueError("A question is required.")

    return (
        "Use only the supplied evidence below. Do not use outside information.\n"
        "Never invent document names, quotations, page numbers, citation keys, or document IDs.\n"
        "Every finding must cite DOCUMENT ID and PAGE from the evidence, plus an EXACT supporting passage copied from EXACT TEXT.\n"
        "If a page mapping is unavailable, use page_number null and say so explicitly.\n"
        "If evidence is insufficient, state that the answer cannot be determined.\n"
        "Do not decide which witness is truthful or assign legal liability.\n"
        "Do not provide legal opinions, legal conclusions, statutory interpretations, or litigation strategy.\n"
        "Distinguish direct quotations from summaries and interpretations.\n"
        "Unsupported claims must be marked claim_kind \"unsupported\" and must never be presented as verified facts.\n\n"
        f"EVIDENCE:\n{evidence_context.strip() or '[No extracted document evidence supplied]'}\n\n"
        f"QUESTION:\n{clean_question}\n\n"
        "Return ONLY valid JSON with this schema:\n"
        "{\n"
        '  "answer_summary": "string",\n'
        '  "findings": [\n'
        "    {\n"
        '      "claim": "string",\n'
        '      "claim_kind": "quotation|summary|interpretation|timeline_event|conflict|unsupported",\n'
        '      "supporting_passage": "exact text copied from EXACT TEXT, or empty",\n'
        '      "citations": [\n'
        "        {\n"
        '          "document_id": "exact DOCUMENT ID from evidence",\n'
        '          "document_name": "exact DOCUMENT name from evidence",\n'
        '          "page_number": 1,\n'
        '          "quoted_passage": "exact contiguous passage from EXACT TEXT"\n'
        "        }\n"
        "      ]\n"
        "    }\n"
        "  ],\n"
        '  "unsupported_or_insufficient": ["string"]\n'
        "}\n"
    )


def find_passage_in_text(quoted_passage: str, source_text: str) -> str | None:
    quote = quoted_passage.strip()
    source = source_text.strip()
    if not quote or not source:
        return None
    if quote in source:
        return quote

    normalized_quote = normalize_passage(quote)
    normalized_source = normalize_passage(source)
    if len(normalized_quote) < MIN_PASSAGE_CHARS:
        return None
    if normalized_quote not in normalized_source:
        return None

    # Recover an original-cased span approximately matching the normalized quote.
    source_tokens = source.split()
    quote_tokens = quote.split()
    if not quote_tokens:
        return None
    needle = normalize_passage(" ".join(quote_tokens))
    for start in range(len(source_tokens)):
        for end in range(start + 1, len(source_tokens) + 1):
            candidate = " ".join(source_tokens[start:end])
            if normalize_passage(candidate) == needle:
                return candidate
            if len(normalize_passage(candidate)) > len(needle) + 20:
                break
    return quote


def verify_citation(
    raw_citation: dict[str, Any],
    registry: dict[str, EvidenceUnit],
    units_by_document: dict[str, list[EvidenceUnit]],
) -> VerifiedCitation:
    issues: list[str] = []
    document_id = str(raw_citation.get("document_id") or "").strip()
    claimed_name = str(raw_citation.get("document_name") or "").strip()
    raw_page = raw_citation.get("page_number", None)
    quoted_passage = str(raw_citation.get("quoted_passage") or "").strip()

    page_number: int | None
    if raw_page in (None, "", "null", "NONE", "none"):
        page_number = None
    else:
        try:
            page_number = int(raw_page)
        except (TypeError, ValueError):
            page_number = None
            issues.append("Page number could not be parsed and is unverifiable.")

    if not document_id or document_id not in units_by_document:
        return VerifiedCitation(
            document_id=document_id or "[missing]",
            document_name=claimed_name or "[unverified]",
            page_number=page_number,
            quoted_passage=quoted_passage,
            matched_passage="",
            citation_key=citation_key_for(document_id or "missing", page_number),
            verification_status="document_unverified",
            issues=tuple(issues + ["Document ID is not present in the supplied evidence."]),
        )

    document_units = units_by_document[document_id]
    canonical_name = document_units[0].document_name
    if claimed_name and normalize_passage(claimed_name) != normalize_passage(canonical_name):
        issues.append(
            f"Claimed document name '{claimed_name}' does not match evidence name '{canonical_name}'."
        )

    key = citation_key_for(document_id, page_number)
    unit = registry.get(key)
    if unit is None:
        available_pages = sorted(
            {unit.page_number for unit in document_units if unit.page_number is not None}
        )
        page_note = (
            "no reliable page mapping"
            if all(unit.page_number is None for unit in document_units)
            else f"available pages: {available_pages}"
        )
        return VerifiedCitation(
            document_id=document_id,
            document_name=canonical_name,
            page_number=page_number,
            quoted_passage=quoted_passage,
            matched_passage="",
            citation_key=key,
            verification_status="page_unverified",
            issues=tuple(issues + [f"Page reference could not be verified ({page_note})."]),
            storage_location=document_units[0].storage_location,
            file_type=document_units[0].file_type,
        )

    if not quoted_passage:
        return VerifiedCitation(
            document_id=document_id,
            document_name=canonical_name,
            page_number=unit.page_number,
            quoted_passage="",
            matched_passage="",
            citation_key=unit.citation_key,
            verification_status="passage_unverified",
            issues=tuple(issues + ["No supporting passage was provided for verification."]),
            storage_location=unit.storage_location,
            file_type=unit.file_type,
        )

    matched = find_passage_in_text(quoted_passage, unit.text_content)
    if matched is None:
        return VerifiedCitation(
            document_id=document_id,
            document_name=canonical_name,
            page_number=unit.page_number,
            quoted_passage=quoted_passage,
            matched_passage="",
            citation_key=unit.citation_key,
            verification_status="passage_unverified",
            issues=tuple(
                issues
                + ["Quoted passage was not found in the cited document page text."]
            ),
            storage_location=unit.storage_location,
            file_type=unit.file_type,
        )

    status = "verified"
    if issues:
        # Name mismatch still allows passage verification, but remains flagged.
        status = "verified_with_warnings"

    return VerifiedCitation(
        document_id=document_id,
        document_name=canonical_name,
        page_number=unit.page_number,
        quoted_passage=quoted_passage,
        matched_passage=matched,
        citation_key=unit.citation_key,
        verification_status=status,
        issues=tuple(issues),
        storage_location=unit.storage_location,
        file_type=unit.file_type,
    )


def _presentation_for(claim_kind: str, citations: tuple[VerifiedCitation, ...]) -> tuple[str, bool]:
    has_verified_source = any(citation.is_verified for citation in citations)

    if claim_kind == "unsupported" or not has_verified_source:
        return "Unverified — do not treat as fact", False
    if claim_kind == "quotation":
        return "Verified quotation", True
    if claim_kind == "summary":
        return "AI-generated summary (sourced)", False
    if claim_kind == "interpretation":
        return "AI-generated interpretation (sourced)", False
    if claim_kind == "timeline_event":
        return "Timeline event (sourced)", False
    if claim_kind == "conflict":
        return "Identified conflict (sourced)", False
    return "Unverified — do not treat as fact", False


def _close_truncated_json(fragment: str) -> str | None:
    """Close brackets on a JSON object cut off mid-stream."""
    in_string = False
    escape = False
    stack: list[str] = []
    for char in fragment:
        if in_string:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            stack.append("}")
        elif char == "[":
            stack.append("]")
        elif char in "}]":
            if not stack or stack[-1] != char:
                return None
            stack.pop()
    if in_string:
        return None
    trimmed = fragment.rstrip()
    if trimmed.endswith(","):
        trimmed = trimmed[:-1].rstrip()
    if not trimmed or trimmed.endswith(":"):
        return None
    return trimmed + "".join(reversed(stack))


def _salvage_truncated_json(text: str) -> dict[str, Any] | None:
    """Keep completed items when the model hits the output limit mid-JSON."""
    start = text.find("{")
    if start < 0:
        return None
    snippet = text[start:]
    in_string = False
    escape = False
    stack: list[str] = []
    cuts: list[int] = []
    for index, char in enumerate(snippet):
        if in_string:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
            continue
        if char == "{":
            stack.append("}")
        elif char == "[":
            stack.append("]")
        elif char in "}]":
            if not stack or stack[-1] != char:
                break
            stack.pop()
            cuts.append(index + 1)
        elif char == "," and stack:
            cuts.append(index)

    for cut in reversed(cuts):
        closed = _close_truncated_json(snippet[:cut])
        if closed is None:
            continue
        try:
            payload = json.loads(closed)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            return payload
    return None


def extract_json_payload(raw_response: str) -> dict[str, Any] | None:
    text = raw_response.strip()
    if not text:
        return None

    candidates = [text]
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    if fenced:
        candidates.insert(0, fenced.group(1))
    brace = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if brace:
        candidates.append(brace.group(0))

    for candidate in candidates:
        try:
            payload = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            return payload
    return _salvage_truncated_json(text)


def verify_analysis(raw_response: str, units: list[EvidenceUnit]) -> VerifiedAnalysis:
    registry = build_evidence_registry(units)
    units_by_document: dict[str, list[EvidenceUnit]] = {}
    for unit in units:
        units_by_document.setdefault(unit.document_id, []).append(unit)

    payload = extract_json_payload(raw_response)
    if payload is None:
        return VerifiedAnalysis(
            answer_summary="",
            findings=(
                VerifiedFinding(
                    claim=raw_response.strip() or "[Empty model response]",
                    claim_kind="unsupported",
                    supporting_passage="",
                    citations=tuple(),
                    issues=(
                        "Model response was not valid structured JSON, so citations could not be verified.",
                    ),
                    presentation_label="Unverified — do not treat as fact",
                    is_verified_fact=False,
                ),
            ),
            unsupported_items=("Structured citation parsing failed.",),
            raw_response=raw_response,
            parse_status="fallback_unstructured",
            issues=("AI output could not be parsed into verifiable citations.",),
        )

    findings: list[VerifiedFinding] = []
    analysis_issues: list[str] = []

    raw_findings = payload.get("findings", [])
    if not isinstance(raw_findings, list):
        raw_findings = []
        analysis_issues.append("Findings field was missing or invalid.")

    for item in raw_findings:
        if not isinstance(item, dict):
            continue
        claim = str(item.get("claim") or "").strip()
        claim_kind = str(item.get("claim_kind") or "unsupported").strip().casefold()
        if claim_kind not in CLAIM_KINDS:
            claim_kind = "unsupported"
        supporting_passage = str(item.get("supporting_passage") or "").strip()
        raw_citations = item.get("citations", [])
        if not isinstance(raw_citations, list):
            raw_citations = []

        verified_citations = tuple(
            verify_citation(citation, registry, units_by_document)
            for citation in raw_citations
            if isinstance(citation, dict)
        )
        finding_issues: list[str] = []
        if claim_kind != "unsupported" and not verified_citations:
            finding_issues.append("No citations were supplied for this finding.")
        if any(not citation.is_verified for citation in verified_citations):
            finding_issues.append("One or more citations could not be fully verified.")

        if supporting_passage and verified_citations:
            matched_any = False
            for citation in verified_citations:
                if citation.matched_passage and find_passage_in_text(
                    supporting_passage, citation.matched_passage
                ):
                    matched_any = True
                    break
                unit = registry.get(citation.citation_key)
                if unit and find_passage_in_text(supporting_passage, unit.text_content):
                    matched_any = True
                    break
            if not matched_any:
                finding_issues.append(
                    "Supporting passage could not be verified against cited sources."
                )

        label, is_verified_fact = _presentation_for(claim_kind, verified_citations)
        if claim_kind != "unsupported" and not any(citation.is_verified for citation in verified_citations):
            label = "Unverified — do not treat as fact"
            is_verified_fact = False

        findings.append(
            VerifiedFinding(
                claim=claim or "[Empty claim]",
                claim_kind=claim_kind,
                supporting_passage=supporting_passage,
                citations=verified_citations,
                issues=tuple(finding_issues),
                presentation_label=label,
                is_verified_fact=is_verified_fact,
            )
        )

    unsupported_raw = payload.get("unsupported_or_insufficient", [])
    unsupported_items = tuple(str(item).strip() for item in unsupported_raw if str(item).strip()) if isinstance(unsupported_raw, list) else tuple()

    return VerifiedAnalysis(
        answer_summary=str(payload.get("answer_summary") or "").strip(),
        findings=tuple(findings),
        unsupported_items=unsupported_items,
        raw_response=raw_response,
        parse_status="structured",
        issues=tuple(analysis_issues),
    )


def pdf_page_count(storage_location: str) -> int | None:
    path = Path(storage_location)
    if not path.is_file():
        return None
    try:
        with fitz.open(path) as pdf:
            return int(pdf.page_count)
    except Exception:
        return None


def render_pdf_page_image(
    storage_location: str,
    page_number: int | None,
    *,
    zoom: float = 2.0,
) -> bytes | None:
    if page_number is None or page_number < 1:
        return None
    path = Path(storage_location)
    if not path.is_file():
        return None
    scale = max(0.5, min(float(zoom), 4.0))
    try:
        with fitz.open(path) as pdf:
            if page_number > pdf.page_count:
                return None
            page = pdf.load_page(page_number - 1)
            pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
            return pixmap.tobytes("png")
    except Exception:
        return None


def citation_link_label(citation: VerifiedCitation) -> str:
    if citation.page_number is None:
        return f"{citation.document_name} (no reliable page mapping)"
    return f"{citation.document_name} — page {citation.page_number}"
