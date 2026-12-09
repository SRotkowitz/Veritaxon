from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.citations import (
    EvidenceUnit,
    VerifiedCitation,
    build_evidence_registry,
    extract_json_payload,
    verify_citation,
)


EPISTEMIC_STATUSES = ("documented_fact", "inference", "uncertainty")

ANALYSIS_FUNCTIONS = {
    "organize": {
        "label": "Organize information",
        "description": "Sort extracted case information into clear categories.",
    },
    "identify": {
        "label": "Find key facts",
        "description": "Pull out important facts, dates, events, people, and statements.",
    },
    "timeline": {
        "label": "Build timeline",
        "description": "Build a chronological timeline of events from the documents.",
    },
    "contradictions": {
        "label": "Find contradictions",
        "description": "Find contradictions and inconsistencies between documents.",
    },
    "gaps": {
        "label": "Find gaps",
        "description": "Find missing information, unanswered questions, and evidentiary gaps.",
    },
}


@dataclass(frozen=True)
class FindingSide:
    """One claim in a contradiction, with the citations that support that claim."""

    claim: str
    citations: tuple[VerifiedCitation, ...]


@dataclass(frozen=True)
class AnalysisItem:
    text: str
    epistemic_status: str
    presentation_label: str
    is_documented_fact: bool
    citations: tuple[VerifiedCitation, ...]
    issues: tuple[str, ...]
    metadata: dict[str, str]
    explanation: str = ""
    sides: tuple[FindingSide, ...] = ()


@dataclass(frozen=True)
class AnalysisSection:
    title: str
    items: tuple[AnalysisItem, ...]


@dataclass(frozen=True)
class AnalysisResult:
    function_id: str
    function_label: str
    sections: tuple[AnalysisSection, ...]
    unsupported_items: tuple[str, ...]
    raw_response: str
    parse_status: str
    issues: tuple[str, ...]


def _common_rules() -> str:
    return (
        "Use only the supplied evidence. Do not use outside information.\n"
        "Never fabricate evidence, quotations, document names, page numbers, or citations.\n"
        "Every factual finding must include citations with exact DOCUMENT ID, page_number, and quoted_passage copied from EXACT TEXT.\n"
        "Set epistemic_status to exactly one of: documented_fact, inference, uncertainty.\n"
        "documented_fact: directly supported by cited exact text.\n"
        "inference: reasoned from cited evidence but not an exact quotation of the conclusion.\n"
        "uncertainty: missing, unclear, or unresolved based on the evidence.\n"
        "Do not provide legal opinions, legal conclusions, statutory interpretations, or litigation strategy.\n"
        "Do not assess liability, credibility contests as truth determinations, or recommended legal actions.\n"
        "If evidence is insufficient, list the gap under unsupported_or_insufficient.\n"
        "On every item include explanation: one short sentence naming the words in the quoted passage that support the item. Do not add facts that are not in the evidence.\n"
        "Return at most 8 items in each list. Keep each text and quoted passage short.\n"
        "When a list has no supported items, include one uncertainty item that says none were found or what is missing.\n"
        "Return ONLY valid JSON. Do not repeat items."
    )


def _findings_pass_rules(function_id: str) -> str:
    """Limits for a timeline or gaps pass that sees cited findings, not the whole file."""
    shared = (
        "The blocks below are findings already extracted from the documents. "
        "They are not the full document.\n"
        "Copy quoted_passage from an EXACT TEXT block. Use that block's DOCUMENT ID and page number.\n"
        "Do not write a passage, page, or document id that is not in one of these blocks.\n"
    )
    if function_id == "timeline":
        return (
            shared
            + "Include a timeline item only when its EXACT TEXT states a date, a time, or an order, and states something that happened.\n"
            + "A name, address, description, amount, or status is not a timeline event when its EXACT TEXT has no date, time, or sequence.\n"
            + "Do not invent an event.\n"
        )
    return (
        shared
        + "Describe a gap only when an EXACT TEXT block says that something is missing, unknown, unrecorded, or unanswered.\n"
        + "Do not invent a gap because a topic is absent from this finding list. "
        + "This list does not contain every gap a full reading of the documents might find.\n"
    )


def build_analysis_prompt(
    function_id: str,
    evidence_context: str,
    *,
    source: str = "documents",
) -> str:
    if function_id not in ANALYSIS_FUNCTIONS:
        raise ValueError(f"Unknown analysis function: {function_id}")
    if source not in {"documents", "findings"}:
        raise ValueError(f"Unknown analysis source: {source}")
    if source == "findings" and function_id not in {"timeline", "gaps"}:
        raise ValueError("Only timeline and gaps can be read from cited findings.")

    context = evidence_context.strip() or "[No extracted document evidence supplied]"
    rules = _common_rules()
    if source == "findings":
        rules = rules + "\n" + _findings_pass_rules(function_id)
    meta = ANALYSIS_FUNCTIONS[function_id]

    if function_id == "organize":
        schema = (
            "{\n"
            '  "categories": [\n'
            "    {\n"
            '      "name": "string",\n'
            '      "items": [\n'
            "        {\n"
            '          "text": "string",\n'
            '          "explanation": "string",\n'
            '          "epistemic_status": "documented_fact|inference|uncertainty",\n'
            '          "citations": [{"document_id":"","document_name":"","page_number":1,"quoted_passage":""}]\n'
            "        }\n"
            "      ]\n"
            "    }\n"
            "  ],\n"
            '  "unsupported_or_insufficient": ["string"]\n'
            "}"
        )
        task = "Organize the extracted case information into meaningful categories."
    elif function_id == "identify":
        schema = (
            "{\n"
            '  "facts": [{"text":"","explanation":"","epistemic_status":"","citations":[]}],\n'
            '  "dates": [{"text":"","explanation":"","epistemic_status":"","citations":[]}],\n'
            '  "events": [{"text":"","explanation":"","epistemic_status":"","citations":[]}],\n'
            '  "people": [{"text":"","explanation":"","epistemic_status":"","citations":[]}],\n'
            '  "statements": [{"text":"","explanation":"","epistemic_status":"","citations":[]}],\n'
            '  "unsupported_or_insufficient": ["string"]\n'
            "}"
        )
        task = "Identify important facts, dates, events, people, and statements."
    elif function_id == "timeline":
        schema = (
            "{\n"
            '  "timeline": [\n'
            "    {\n"
            '      "date_or_sequence": "string",\n'
            '      "event": "string",\n'
            '      "explanation": "string",\n'
            '      "epistemic_status": "documented_fact|inference|uncertainty",\n'
            '      "citations": [{"document_id":"","document_name":"","page_number":1,"quoted_passage":""}]\n'
            "    }\n"
            "  ],\n"
            '  "unsupported_or_insufficient": ["string"]\n'
            "}"
        )
        task = "Generate a chronological timeline from the evidence."
    elif function_id == "contradictions":
        schema = (
            "{\n"
            '  "contradictions": [\n'
            "    {\n"
            '      "description": "string",\n'
            '      "explanation": "string",\n'
            '      "epistemic_status": "inference|uncertainty",\n'
            '      "sides": [\n'
            '        {"claim":"string","citations":[{"document_id":"","document_name":"","page_number":1,"quoted_passage":""}]},\n'
            '        {"claim":"string","citations":[{"document_id":"","document_name":"","page_number":1,"quoted_passage":""}]}\n'
            "      ]\n"
            "    }\n"
            "  ],\n"
            '  "unsupported_or_insufficient": ["string"]\n'
            "}"
        )
        task = "Detect contradictions and inconsistencies between documents."
    else:
        schema = (
            "{\n"
            '  "gaps": [\n'
            "    {\n"
            '      "description": "string",\n'
            '      "explanation": "string",\n'
            '      "gap_type": "missing_information|unanswered_question|evidentiary_gap",\n'
            '      "epistemic_status": "uncertainty",\n'
            '      "related_citations": [{"document_id":"","document_name":"","page_number":1,"quoted_passage":""}]\n'
            "    }\n"
            "  ],\n"
            '  "unsupported_or_insufficient": ["string"]\n'
            "}"
        )
        task = "Identify missing information, unanswered questions, and potential evidentiary gaps."

    if source == "findings" and function_id == "timeline":
        task = "Select a chronological timeline from the cited findings only."
    elif source == "findings" and function_id == "gaps":
        task = "Select gaps that the cited findings themselves state."

    heading = "FINDINGS ALREADY EXTRACTED" if source == "findings" else "EVIDENCE"
    return (
        f"Veritaxon analysis function: {meta['label']}\n"
        f"Task: {task}\n"
        f"{rules}\n\n"
        f"{heading}:\n{context}\n\n"
        f"JSON schema:\n{schema}\n"
    )


def _presentation_for(status: str, has_verified_source: bool) -> tuple[str, bool]:
    if status == "documented_fact" and has_verified_source:
        return "Documented fact", True
    if status == "documented_fact" and not has_verified_source:
        return "Unverified — do not treat as documented fact", False
    if status == "inference" and has_verified_source:
        return "Inference (sourced)", False
    if status == "inference":
        return "Unverified inference — do not treat as fact", False
    if status == "uncertainty":
        return "Uncertainty / evidentiary gap", False
    return "Unverified — do not treat as fact", False


def _normalize_status(raw: str, *, default: str = "uncertainty") -> str:
    status = str(raw or "").strip().casefold()
    if status in EPISTEMIC_STATUSES:
        return status
    return default


def _verify_citation_list(
    raw_citations: Any,
    registry: dict[str, EvidenceUnit],
    units_by_document: dict[str, list[EvidenceUnit]],
) -> tuple[VerifiedCitation, ...]:
    if not isinstance(raw_citations, list):
        return tuple()
    verified = []
    for citation in raw_citations:
        if isinstance(citation, dict):
            verified.append(verify_citation(citation, registry, units_by_document))
    return tuple(verified)


def _item_explanation(raw: Any) -> str:
    if not isinstance(raw, dict):
        return ""
    return " ".join(str(raw.get("explanation") or "").split())


def _make_item(
    text: str,
    epistemic_status: str,
    citations: tuple[VerifiedCitation, ...],
    extra_issues: list[str] | None = None,
    metadata: dict[str, str] | None = None,
    explanation: str = "",
    sides: tuple[FindingSide, ...] = (),
) -> AnalysisItem:
    issues = list(extra_issues or [])
    verified_sources = tuple(citation for citation in citations if citation.is_verified)
    claimed_documented_fact = epistemic_status == "documented_fact"

    if claimed_documented_fact and not verified_sources:
        issues.append("Documented facts require at least one verified source citation.")
    if claimed_documented_fact and not citations:
        issues.append("No source references were provided.")
    if any(not citation.is_verified for citation in citations):
        issues.append("One or more citations could not be verified against local evidence.")

    # Reject documented_fact claims that lack verified passages — never keep them as facts.
    if claimed_documented_fact and not verified_sources:
        epistemic_status = "uncertainty"
        label = "Unverified — do not treat as documented fact"
        is_documented = False
    else:
        label, is_documented = _presentation_for(epistemic_status, bool(verified_sources))

    # Documented facts only retain verified citations; unverified ones stay attached to
    # demoted/unverified items so the failure remains visible.
    retained_citations = verified_sources if is_documented else citations

    return AnalysisItem(
        text=text.strip() or "[Empty item]",
        epistemic_status=epistemic_status,
        presentation_label=label,
        is_documented_fact=is_documented,
        citations=retained_citations,
        issues=tuple(issues),
        metadata=metadata or {},
        explanation=" ".join(explanation.split()),
        sides=sides,
    )


def validate_analysis_response(
    function_id: str,
    raw_response: str,
    units: list[EvidenceUnit],
) -> AnalysisResult:
    if function_id not in ANALYSIS_FUNCTIONS:
        raise ValueError(f"Unknown analysis function: {function_id}")

    registry = build_evidence_registry(units)
    units_by_document: dict[str, list[EvidenceUnit]] = {}
    for unit in units:
        units_by_document.setdefault(unit.document_id, []).append(unit)

    label = ANALYSIS_FUNCTIONS[function_id]["label"]
    payload = extract_json_payload(raw_response)
    if payload is None:
        return AnalysisResult(
            function_id=function_id,
            function_label=label,
            sections=(
                AnalysisSection(
                    title="Unvalidated output",
                    items=(
                        _make_item(
                            raw_response,
                            "uncertainty",
                            tuple(),
                            ["Model response was not valid JSON and was not displayed as findings."],
                        ),
                    ),
                ),
            ),
            unsupported_items=("Structured response parsing failed.",),
            raw_response=raw_response,
            parse_status="fallback_unstructured",
            issues=("AI output could not be validated before display.",),
        )

    sections: list[AnalysisSection] = []
    issues: list[str] = []

    if function_id == "organize":
        categories = payload.get("categories", [])
        if not isinstance(categories, list):
            categories = []
            issues.append("categories field was missing or invalid.")
        for category in categories:
            if not isinstance(category, dict):
                continue
            name = str(category.get("name") or "Untitled category").strip()
            items_raw = category.get("items", [])
            items = []
            if isinstance(items_raw, list):
                for item in items_raw:
                    if not isinstance(item, dict):
                        continue
                    citations = _verify_citation_list(
                        item.get("citations"), registry, units_by_document
                    )
                    items.append(
                        _make_item(
                            str(item.get("text") or ""),
                            _normalize_status(item.get("epistemic_status")),
                            citations,
                            explanation=_item_explanation(item),
                        )
                    )
            sections.append(AnalysisSection(title=name, items=tuple(items)))

    elif function_id == "identify":
        for key, title in (
            ("facts", "Facts"),
            ("dates", "Dates"),
            ("events", "Events"),
            ("people", "People"),
            ("statements", "Statements"),
        ):
            values = payload.get(key, [])
            items = []
            if isinstance(values, list):
                for item in values:
                    if not isinstance(item, dict):
                        continue
                    citations = _verify_citation_list(
                        item.get("citations"), registry, units_by_document
                    )
                    items.append(
                        _make_item(
                            str(item.get("text") or ""),
                            _normalize_status(item.get("epistemic_status")),
                            citations,
                            explanation=_item_explanation(item),
                        )
                    )
            sections.append(AnalysisSection(title=title, items=tuple(items)))

    elif function_id == "timeline":
        timeline = payload.get("timeline", [])
        items = []
        if isinstance(timeline, list):
            for item in timeline:
                if not isinstance(item, dict):
                    continue
                citations = _verify_citation_list(
                    item.get("citations"), registry, units_by_document
                )
                sequence = str(item.get("date_or_sequence") or "").strip()
                event = str(item.get("event") or "").strip()
                text = f"{sequence}: {event}".strip(": ").strip()
                items.append(
                    _make_item(
                        text,
                        _normalize_status(item.get("epistemic_status")),
                        citations,
                        metadata={"date_or_sequence": sequence, "event": event},
                        explanation=_item_explanation(item),
                    )
                )
        else:
            issues.append("timeline field was missing or invalid.")
        sections.append(AnalysisSection(title="Chronological timeline", items=tuple(items)))

    elif function_id == "contradictions":
        contradictions = payload.get("contradictions", [])
        items = []
        if isinstance(contradictions, list):
            for item in contradictions:
                if not isinstance(item, dict):
                    continue
                side_issues: list[str] = []
                side_citations: list[VerifiedCitation] = []
                sides = item.get("sides", [])
                side_summaries = []
                kept_sides: list[FindingSide] = []
                if isinstance(sides, list):
                    for side in sides:
                        if not isinstance(side, dict):
                            continue
                        claim = str(side.get("claim") or "").strip()
                        citations = _verify_citation_list(
                            side.get("citations"), registry, units_by_document
                        )
                        side_citations.extend(citations)
                        if not citations:
                            side_issues.append("A contradiction side is missing source citations.")
                        if claim:
                            side_summaries.append(claim)
                        kept_sides.append(FindingSide(claim=claim, citations=citations))
                description = str(item.get("description") or "").strip()
                if not description and side_summaries:
                    description = " vs ".join(side_summaries)
                status = _normalize_status(item.get("epistemic_status"), default="inference")
                if status == "documented_fact":
                    status = "inference"
                    side_issues.append(
                        "Contradictions are comparative and cannot be labeled documented facts."
                    )
                items.append(
                    _make_item(
                        description,
                        status,
                        tuple(side_citations),
                        side_issues,
                        explanation=_item_explanation(item),
                        sides=tuple(kept_sides),
                    )
                )
        else:
            issues.append("contradictions field was missing or invalid.")
        sections.append(AnalysisSection(title="Contradictions and inconsistencies", items=tuple(items)))

    else:
        gaps = payload.get("gaps", [])
        items = []
        if isinstance(gaps, list):
            for item in gaps:
                if not isinstance(item, dict):
                    continue
                citations = _verify_citation_list(
                    item.get("related_citations"), registry, units_by_document
                )
                gap_type = str(item.get("gap_type") or "evidentiary_gap").strip()
                items.append(
                    _make_item(
                        str(item.get("description") or ""),
                        "uncertainty",
                        citations,
                        metadata={"gap_type": gap_type},
                        explanation=_item_explanation(item),
                    )
                )
        else:
            issues.append("gaps field was missing or invalid.")
        sections.append(AnalysisSection(title="Missing information and gaps", items=tuple(items)))

    unsupported_raw = payload.get("unsupported_or_insufficient", [])
    unsupported_items = (
        tuple(str(item).strip() for item in unsupported_raw if str(item).strip())
        if isinstance(unsupported_raw, list)
        else tuple()
    )

    return AnalysisResult(
        function_id=function_id,
        function_label=label,
        sections=tuple(sections),
        unsupported_items=unsupported_items,
        raw_response=raw_response,
        parse_status="structured",
        issues=tuple(issues),
    )
