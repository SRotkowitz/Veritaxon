from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING

from app.analysis import AnalysisItem, AnalysisResult, FindingSide
from app.citations import EvidenceUnit, VerifiedCitation, citation_link_label

if TYPE_CHECKING:
    from app.database import Database


WORKSPACE_SECTION_ORDER = (
    "facts",
    "timeline",
    "contradictions",
    "gaps",
)

WORKSPACE_SECTION_TITLES = {
    "facts": "Key facts",
    "timeline": "Timeline",
    "contradictions": "Contradictions",
    "gaps": "Gaps & missing information",
}

# Map analysis output into the fixed center-workspace sections.
FUNCTION_SECTION_MAP = {
    "organize": ("facts",),
    "identify": ("facts",),
    "timeline": ("timeline",),
    "contradictions": ("contradictions",),
    "gaps": ("gaps",),
}


@dataclass(frozen=True)
class WorkspaceFinding:
    finding_id: str
    section_id: str
    ai_description: str
    epistemic_status: str
    presentation_label: str
    is_documented_fact: bool
    origin_label: str
    subcategory: str
    citations: tuple[VerifiedCitation, ...]
    issues: tuple[str, ...]
    metadata: dict[str, str] = field(default_factory=dict)
    explanation: str = ""
    finding_type: str = ""
    review_state: str = "new"
    human_verification: str = ""
    sides: tuple[FindingSide, ...] = ()

    @property
    def evidence_excerpts(self) -> tuple[str, ...]:
        excerpts = []
        for citation in self.citations:
            # Only verified matched passages are original evidence; never fall back to
            # unverified AI-quoted text (wrong-document citations must not appear as facts).
            if not citation.is_verified:
                continue
            passage = citation.matched_passage.strip()
            if passage and passage not in excerpts:
                excerpts.append(passage)
        return tuple(excerpts)


@dataclass
class CaseWorkspace:
    case_id: int | None = None
    case_name: str = ""
    sections: dict[str, list[WorkspaceFinding]] = field(default_factory=dict)
    unsupported_items: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    source_function_ids: list[str] = field(default_factory=list)
    analyzed_at: str = ""

    def __post_init__(self) -> None:
        if not self.sections:
            self.sections = {section_id: [] for section_id in WORKSPACE_SECTION_ORDER}

    def section_items(self, section_id: str) -> list[WorkspaceFinding]:
        return list(self.sections.get(section_id, []))

    def total_findings(self) -> int:
        return sum(len(items) for items in self.sections.values())


def cited_finding_blocks(findings: list[WorkspaceFinding]) -> list[str]:
    """Verified findings only, with the page and the passage that matched it."""
    blocks: list[str] = []
    for finding in findings:
        description = " ".join(finding.ai_description.split())
        if not description:
            continue
        for citation in finding.citations:
            passage = citation.matched_passage.strip()
            if not citation.is_verified or not passage:
                continue
            if citation.page_number is None:
                location = "NO RELIABLE PAGE MAPPING"
            else:
                location = f"PAGE {citation.page_number}"
            blocks.append(
                f"FINDING TYPE: {finding.finding_type or 'finding'}\n"
                f"DOCUMENT: {citation.document_name}\n"
                f"DOCUMENT ID: {citation.document_id}\n"
                f"LOCATION: {location}\n"
                f"EXACT TEXT:\n{passage}\n"
                f"FINDING: {description}"
            )
    return blocks


def cited_finding_contexts(findings: list[WorkspaceFinding], max_chars: int = 12000) -> list[str]:
    """Split cited findings into model calls. Does not drop the tail of the list."""
    if max_chars < 500:
        max_chars = 500
    blocks = cited_finding_blocks(findings)
    if not blocks:
        return []
    separator = "\n\n====================\n\n"
    contexts: list[str] = []
    current: list[str] = []
    current_len = 0
    for block in blocks:
        extra = len(block) if not current else len(separator) + len(block)
        if current and current_len + extra > max_chars:
            contexts.append(separator.join(current))
            current = [block]
            current_len = len(block)
        else:
            current.append(block)
            current_len += extra
    if current:
        contexts.append(separator.join(current))
    return contexts


def format_findings_context(workspace: CaseWorkspace, max_chars: int = 12000) -> str:
    """Compact findings from every part, for one cross-document comparison."""
    blocks: list[str] = []
    for section_id in ("facts", "timeline", "gaps"):
        for finding in workspace.section_items(section_id):
            citation = next((item for item in finding.citations if item.is_verified), None)
            excerpt = finding.evidence_excerpts[0] if finding.evidence_excerpts else ""
            if citation and excerpt:
                if citation.page_number is None:
                    location = "NO RELIABLE PAGE MAPPING"
                else:
                    location = f"PAGE {citation.page_number}"
                blocks.append(
                    f"DOCUMENT: {citation.document_name}\n"
                    f"DOCUMENT ID: {citation.document_id}\n"
                    f"LOCATION: {location}\n"
                    f"EXACT TEXT:\n{excerpt}\n"
                    f"FINDING: {finding.ai_description}"
                )
            elif finding.ai_description.strip():
                blocks.append(f"FINDING: {finding.ai_description.strip()}")
    if not blocks:
        return "[No extracted findings were available to compare.]"
    text = (
        "These items were extracted from every part of the case documents. "
        "Compare them for contradictions.\n\n"
        + "\n\n====================\n\n".join(blocks)
    )
    if len(text) <= max_chars:
        return text
    marker = "\n\n[Findings list truncated to the character limit]"
    return text[: max(0, max_chars - len(marker))] + marker


def empty_workspace(case_id: int | None = None, case_name: str = "") -> CaseWorkspace:
    return CaseWorkspace(case_id=case_id, case_name=case_name)


def _origin_label(item: AnalysisItem) -> str:
    if item.is_documented_fact:
        return "Verified evidence"
    if item.epistemic_status == "inference":
        return "Sourced inference"
    if item.epistemic_status == "uncertainty":
        return "Uncertainty / gap"
    return "Unverified"


_IDENTIFY_TYPES = {
    "Facts": "fact",
    "Dates": "date",
    "Events": "event",
    "People": "person",
    "Statements": "statement",
}

_DATE_FORMATS = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%m/%d/%Y",
    "%m/%d/%y",
    "%B %d, %Y",
    "%b %d, %Y",
    "%B %d %Y",
    "%b %d %Y",
    "%d %B %Y",
    "%d %b %Y",
    "%B %d",
    "%b %d",
)


def timeline_sort_key(finding: WorkspaceFinding) -> tuple:
    """Dated events first, then month-and-day, then text that is not a date."""
    raw = " ".join((finding.metadata.get("date_or_sequence") or "").split())
    for fmt in _DATE_FORMATS:
        try:
            parsed = datetime.strptime(raw, fmt)
        except ValueError:
            continue
        if "%Y" in fmt or "%y" in fmt:
            return (0, parsed.isoformat(), finding.finding_id)
        return (1, parsed.month, parsed.day, finding.finding_id)
    return (2, raw.casefold(), finding.finding_id)


def ordered_section_items(workspace: CaseWorkspace, section_id: str) -> list[WorkspaceFinding]:
    items = workspace.section_items(section_id)
    if section_id != "timeline":
        return items
    return sorted(items, key=timeline_sort_key)


def _finding_from_item(
    item: AnalysisItem,
    section_id: str,
    subcategory: str = "",
    finding_type: str = "",
) -> WorkspaceFinding:
    citations = item.citations
    if item.sides:
        gathered: list[VerifiedCitation] = []
        for side in item.sides:
            gathered.extend(side.citations)
        if gathered:
            citations = tuple(gathered)
    return WorkspaceFinding(
        finding_id=str(uuid.uuid4()),
        section_id=section_id,
        ai_description=item.text,
        epistemic_status=item.epistemic_status,
        presentation_label=item.presentation_label,
        is_documented_fact=item.is_documented_fact,
        origin_label=_origin_label(item),
        subcategory=subcategory,
        citations=citations,
        issues=item.issues,
        metadata=dict(item.metadata),
        explanation=item.explanation,
        finding_type=finding_type,
        sides=item.sides,
    )


def merge_analysis_result(
    workspace: CaseWorkspace,
    result: AnalysisResult,
    *,
    replace_target_sections: bool = True,
) -> CaseWorkspace:
    """Fold a validated analysis result into the fixed center-workspace sections."""
    target_sections = FUNCTION_SECTION_MAP.get(result.function_id, ())
    if not target_sections:
        return workspace

    sections = {key: list(value) for key, value in workspace.sections.items()}
    for section_id in WORKSPACE_SECTION_ORDER:
        sections.setdefault(section_id, [])

    if replace_target_sections:
        for section_id in target_sections:
            sections[section_id] = []

    new_findings: list[WorkspaceFinding] = []
    if result.function_id == "organize":
        for section in result.sections:
            for item in section.items:
                new_findings.append(
                    _finding_from_item(item, "facts", subcategory=section.title, finding_type="fact")
                )
    elif result.function_id == "identify":
        for section in result.sections:
            for item in section.items:
                new_findings.append(
                    _finding_from_item(
                        item,
                        "facts",
                        subcategory=section.title,
                        finding_type=_IDENTIFY_TYPES.get(section.title, "fact"),
                    )
                )
    elif result.function_id == "timeline":
        for section in result.sections:
            for item in section.items:
                new_findings.append(_finding_from_item(item, "timeline", finding_type="timeline"))
    elif result.function_id == "contradictions":
        for section in result.sections:
            for item in section.items:
                new_findings.append(
                    _finding_from_item(item, "contradictions", finding_type="contradiction")
                )
    elif result.function_id == "gaps":
        for section in result.sections:
            for item in section.items:
                new_findings.append(_finding_from_item(item, "gaps", finding_type="gap"))

    for finding in new_findings:
        sections[finding.section_id].append(finding)

    source_ids = list(workspace.source_function_ids)
    if result.function_id not in source_ids:
        source_ids.append(result.function_id)

    unsupported = list(workspace.unsupported_items)
    for item in result.unsupported_items:
        if item not in unsupported:
            unsupported.append(item)

    issues = list(workspace.issues)
    for issue in result.issues:
        if issue not in issues:
            issues.append(issue)
    if result.parse_status != "structured":
        message = f"{result.function_label} output failed validation and was not trusted as workspace content."
        if message not in issues:
            issues.append(message)

    return CaseWorkspace(
        case_id=workspace.case_id,
        case_name=workspace.case_name,
        sections=sections,
        unsupported_items=unsupported,
        issues=issues,
        source_function_ids=source_ids,
        analyzed_at=workspace.analyzed_at,
    )


def filter_workspace_findings(
    findings: list[WorkspaceFinding],
    query: str,
) -> list[WorkspaceFinding]:
    needle = " ".join(query.split()).casefold()
    if not needle:
        return findings
    matched = []
    for finding in findings:
        haystacks = [
            finding.ai_description,
            finding.subcategory,
            finding.presentation_label,
            finding.origin_label,
            " ".join(finding.evidence_excerpts),
            " ".join(citation_link_label(citation) for citation in finding.citations),
        ]
        if any(needle in value.casefold() for value in haystacks if value):
            matched.append(finding)
    return matched


def source_viewer_payload(
    citation: VerifiedCitation,
    evidence_units: list[EvidenceUnit],
) -> dict:
    page_text = next(
        (
            unit.text_content
            for unit in evidence_units
            if unit.citation_key == citation.citation_key
        ),
        "",
    )
    return {
        "document_id": citation.document_id,
        "document_name": citation.document_name,
        "page_number": citation.page_number,
        "matched_passage": citation.matched_passage,
        "storage_location": citation.storage_location,
        "file_type": citation.file_type,
        "page_text": page_text,
        "citation_label": citation_link_label(citation),
    }


def workspace_section_summary(workspace: CaseWorkspace) -> dict[str, int]:
    return {
        section_id: len(workspace.section_items(section_id))
        for section_id in WORKSPACE_SECTION_ORDER
    }


def _citation_to_dict(citation: VerifiedCitation) -> dict:
    return {
        "document_id": citation.document_id,
        "document_name": citation.document_name,
        "page_number": citation.page_number,
        "quoted_passage": citation.quoted_passage,
        "matched_passage": citation.matched_passage,
        "citation_key": citation.citation_key,
        "verification_status": citation.verification_status,
        "issues": list(citation.issues),
        "storage_location": citation.storage_location,
        "file_type": citation.file_type,
    }


def _citation_from_dict(raw: dict) -> VerifiedCitation:
    page = raw.get("page_number")
    if page is not None and page != "":
        try:
            page = int(page)
        except (TypeError, ValueError):
            page = None
    else:
        page = None
    issues = raw.get("issues") or []
    return VerifiedCitation(
        document_id=str(raw.get("document_id") or ""),
        document_name=str(raw.get("document_name") or ""),
        page_number=page,
        quoted_passage=str(raw.get("quoted_passage") or ""),
        matched_passage=str(raw.get("matched_passage") or ""),
        citation_key=str(raw.get("citation_key") or ""),
        verification_status=str(raw.get("verification_status") or ""),
        issues=tuple(str(item) for item in issues),
        storage_location=str(raw.get("storage_location") or ""),
        file_type=str(raw.get("file_type") or ""),
    )


def sides_to_json(sides: tuple[FindingSide, ...]) -> str:
    payload = [
        {"claim": side.claim, "citations": [_citation_to_dict(citation) for citation in side.citations]}
        for side in sides
    ]
    return json.dumps(payload)


def sides_from_json(raw: str) -> tuple[FindingSide, ...]:
    try:
        payload = json.loads(raw or "[]")
    except json.JSONDecodeError:
        return ()
    if not isinstance(payload, list):
        return ()
    sides: list[FindingSide] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        citations = []
        for citation in item.get("citations") or []:
            if isinstance(citation, dict):
                citations.append(_citation_from_dict(citation))
        sides.append(FindingSide(claim=str(item.get("claim") or ""), citations=tuple(citations)))
    return tuple(sides)


def save_case_workspace(database: Database, workspace: CaseWorkspace) -> None:
    """Persist validated workspace findings for a case. Replaces prior findings for that case only."""
    if workspace.case_id is None:
        raise ValueError("Workspace case_id is required to save findings")

    findings_rows: list[dict] = []
    citation_rows: list[dict] = []
    sort_order = 0
    for section_id in WORKSPACE_SECTION_ORDER:
        for finding in workspace.section_items(section_id):
            findings_rows.append(
                {
                    "finding_id": finding.finding_id,
                    "section_id": finding.section_id,
                    "ai_description": finding.ai_description,
                    "epistemic_status": finding.epistemic_status,
                    "presentation_label": finding.presentation_label,
                    "is_documented_fact": finding.is_documented_fact,
                    "origin_label": finding.origin_label,
                    "subcategory": finding.subcategory,
                    "issues": list(finding.issues),
                    "metadata": dict(finding.metadata),
                    "sort_order": sort_order,
                    "explanation": finding.explanation,
                    "finding_type": finding.finding_type,
                    "review_state": finding.review_state or "new",
                    "sides_json": sides_to_json(finding.sides),
                    "human_verification": finding.human_verification or "",
                }
            )
            for citation_index, citation in enumerate(finding.citations):
                citation_rows.append(
                    {
                        "finding_id": finding.finding_id,
                        "document_id": citation.document_id,
                        "document_name": citation.document_name,
                        "page_number": citation.page_number,
                        "quoted_passage": citation.quoted_passage,
                        "matched_passage": citation.matched_passage,
                        "citation_key": citation.citation_key,
                        "verification_status": citation.verification_status,
                        "issues": list(citation.issues),
                        "storage_location": citation.storage_location,
                        "file_type": citation.file_type,
                        "sort_order": citation_index,
                    }
                )
            sort_order += 1

    database.replace_workspace_findings(
        workspace.case_id,
        findings_rows,
        citation_rows,
        list(workspace.unsupported_items),
        list(workspace.issues),
        list(workspace.source_function_ids),
    )


def load_case_workspace(
    database: Database,
    case_id: int,
    case_name: str = "",
) -> CaseWorkspace:
    """Load persisted workspace findings for a case, or an empty workspace if none exist."""
    payload = database.load_workspace_findings(case_id)
    citations_by_finding: dict[str, list[VerifiedCitation]] = {}
    for row in payload["citations"]:
        citations_by_finding.setdefault(row["finding_id"], []).append(
            VerifiedCitation(
                document_id=row["document_id"],
                document_name=row["document_name"],
                page_number=row["page_number"],
                quoted_passage=row["quoted_passage"],
                matched_passage=row["matched_passage"],
                citation_key=row["citation_key"],
                verification_status=row["verification_status"],
                issues=tuple(row.get("issues") or ()),
                storage_location=row.get("storage_location", ""),
                file_type=row.get("file_type", ""),
            )
        )

    sections: dict[str, list[WorkspaceFinding]] = {
        section_id: [] for section_id in WORKSPACE_SECTION_ORDER
    }
    for row in payload["findings"]:
        section_id = row["section_id"]
        if section_id not in sections:
            sections[section_id] = []
        sections[section_id].append(
            WorkspaceFinding(
                finding_id=row["finding_id"],
                section_id=section_id,
                ai_description=row["ai_description"],
                epistemic_status=row["epistemic_status"],
                presentation_label=row["presentation_label"],
                is_documented_fact=bool(row["is_documented_fact"]),
                origin_label=row.get("origin_label", ""),
                subcategory=row.get("subcategory", ""),
                citations=tuple(citations_by_finding.get(row["finding_id"], [])),
                issues=tuple(row.get("issues") or ()),
                metadata={str(key): str(value) for key, value in dict(row.get("metadata") or {}).items()},
                explanation=str(row.get("explanation") or ""),
                finding_type=str(row.get("finding_type") or ""),
                review_state=str(row.get("review_state") or "new"),
                human_verification=str(row.get("human_verification") or ""),
                sides=sides_from_json(str(row.get("sides_json") or "[]")),
            )
        )

    meta = payload["meta"]
    return CaseWorkspace(
        case_id=case_id,
        case_name=case_name,
        sections=sections,
        unsupported_items=list(meta.get("unsupported") or []),
        issues=list(meta.get("issues") or []),
        source_function_ids=list(meta.get("source_function_ids") or []),
        analyzed_at=str(meta.get("updated_at") or "") if meta.get("source_function_ids") else "",
    )


def clear_case_workspace(database: Database, case_id: int) -> None:
    """Clear persisted workspace findings for a case without touching documents."""
    database.clear_workspace_findings(case_id)
