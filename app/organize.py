"""Rank and categorize findings that were already extracted.

The model does not write new findings. It assigns each saved finding to a
short category and marks up to five highlights for that section.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Callable

from app.citations import extract_json_payload
from app.workspace import WORKSPACE_SECTION_TITLES, CaseWorkspace, WorkspaceFinding

MAX_REVIEW_CHARS = 12000
MAX_CATEGORIES = 6
MAX_HIGHLIGHTS = 5
REVIEW_SECTIONS = ("facts", "timeline", "gaps")

GenerateText = Callable[[str], str]


@dataclass(frozen=True)
class RankMark:
    category: str
    order: int
    highlight_rank: int
    category_index: int


@dataclass(frozen=True)
class _Draft:
    category: str
    order: int
    highlight: bool


def review_block(finding: WorkspaceFinding) -> str:
    """One finding, without its quote, for a ranking call."""
    status = "documented" if finding.is_documented_fact else finding.epistemic_status
    source = "none"
    for citation in finding.citations:
        if citation.is_verified and citation.document_name.strip():
            source = citation.document_name.strip()
            break
    sentence = " ".join(finding.ai_description.split())
    if len(sentence) > 500:
        sentence = sentence[:500].rstrip()
    return f"ID: {finding.finding_id}\nSTATUS: {status}\nSOURCE: {source}\nFINDING: {sentence}"


def review_batches(findings: list[WorkspaceFinding], max_chars: int = MAX_REVIEW_CHARS) -> list[list[WorkspaceFinding]]:
    """Split findings so each ranking call stays within the character cap."""
    if max_chars < 80:
        max_chars = 80
    batches: list[list[WorkspaceFinding]] = []
    current: list[WorkspaceFinding] = []
    current_len = 0
    for finding in findings:
        block = review_block(finding)
        extra = len(block) if not current else len(block) + 2
        if current and current_len + extra > max_chars:
            batches.append(current)
            current = [finding]
            current_len = len(block)
        else:
            current.append(finding)
            current_len += extra
    if current:
        batches.append(current)
    return batches


def build_rank_prompt(section_title: str, body: str, *, merge: bool = False) -> str:
    intro = (
        f"These {section_title} were ranked in parts. "
        "Choose one set of categories and highlights for the whole section.\n"
        if merge
        else f"Organize these {section_title}.\n"
    )
    return (
        "Rank these findings.\n"
        f"{intro}"
        "Do not add findings and do not change their text.\n"
        "Use at most 6 short category names drawn from this case. "
        "Assign every ID to exactly one of those names.\n"
        "Mark at most 5 highlights. Prefer a documented finding that names a party, "
        "a date, an amount, or an obligation. Do not highlight two findings that say the same thing.\n"
        "Return ONLY valid JSON:\n"
        '{"categories":["name"],"assignments":[{"id":"","category":"name","order":1,"highlight":false}]}\n\n'
        f"FINDINGS:\n{body}"
    )


def _clean_name(value: object) -> str:
    return " ".join(str(value or "").split())


def _as_int(value: object) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def parse_rank_response(raw: str, valid_ids: set[str]) -> tuple[list[str], dict[str, _Draft]]:
    payload = extract_json_payload(raw or "") or {}
    categories: list[str] = []
    for name in payload.get("categories") or []:
        clean = _clean_name(name)
        if clean and clean not in categories:
            categories.append(clean)
    drafts: dict[str, _Draft] = {}
    for item in payload.get("assignments") or []:
        if not isinstance(item, dict):
            continue
        finding_id = str(item.get("id") or "").strip()
        if finding_id not in valid_ids or finding_id in drafts:
            continue
        category = _clean_name(item.get("category"))
        if category and category not in categories:
            categories.append(category)
        highlight = item.get("highlight") is True or str(item.get("highlight")).strip().casefold() == "true"
        drafts[finding_id] = _Draft(
            category=category,
            order=_as_int(item.get("order")),
            highlight=highlight,
        )
    return categories, drafts


def _sentence_key(finding: WorkspaceFinding) -> str:
    return " ".join(finding.ai_description.split()).casefold()


def finalize_ranks(
    findings: list[WorkspaceFinding],
    categories: list[str],
    drafts: dict[str, _Draft],
) -> dict[str, RankMark]:
    """Keep at most six categories and five highlights. Every finding is assigned."""
    if not findings:
        return {}
    named = [name for name in categories if name]
    counts: dict[str, int] = {}
    for draft in drafts.values():
        if draft.category:
            counts[draft.category] = counts.get(draft.category, 0) + 1
    kept: list[str] = []
    for name in named:
        if name not in kept:
            kept.append(name)
        if len(kept) == MAX_CATEGORIES:
            break
    if not kept:
        kept = ["Other"]
    sink = kept[-1]
    by_id = {finding.finding_id: finding for finding in findings}

    def category_for(finding_id: str) -> str:
        draft = drafts.get(finding_id)
        name = draft.category if draft and draft.category else ""
        if name in kept:
            return name
        return sink

    highlighted = [finding_id for finding_id, draft in drafts.items() if draft.highlight and finding_id in by_id]
    highlighted.sort(
        key=lambda finding_id: (
            0 if by_id[finding_id].is_documented_fact else 1,
            drafts[finding_id].order,
            finding_id,
        )
    )
    chosen: list[str] = []
    seen: set[str] = set()
    for finding_id in highlighted:
        text = _sentence_key(by_id[finding_id])
        if not text or text in seen:
            continue
        seen.add(text)
        chosen.append(finding_id)
        if len(chosen) == MAX_HIGHLIGHTS:
            break
    if len(chosen) < min(MAX_HIGHLIGHTS, len(findings)):
        remainder = sorted(
            findings,
            key=lambda finding: (0 if finding.is_documented_fact else 1, finding.finding_id),
        )
        for finding in remainder:
            if finding.finding_id in chosen:
                continue
            text = _sentence_key(finding)
            if not text or text in seen:
                continue
            seen.add(text)
            chosen.append(finding.finding_id)
            if len(chosen) == MAX_HIGHLIGHTS:
                break
    highlight_rank = {finding_id: index for index, finding_id in enumerate(chosen, start=1)}
    marks: dict[str, RankMark] = {}
    for finding in findings:
        category = category_for(finding.finding_id)
        draft = drafts.get(finding.finding_id)
        marks[finding.finding_id] = RankMark(
            category=category,
            order=draft.order if draft and draft.order > 0 else 0,
            highlight_rank=highlight_rank.get(finding.finding_id, 0),
            category_index=kept.index(category),
        )
    return marks


def _join_blocks(findings: list[WorkspaceFinding]) -> str:
    return "\n\n".join(review_block(finding) for finding in findings)


def rank_section(
    findings: list[WorkspaceFinding],
    generate: GenerateText,
    section_id: str = "facts",
    max_chars: int = MAX_REVIEW_CHARS,
) -> dict[str, RankMark]:
    """Ask the model to categorize and highlight this section. Findings text is unchanged."""
    if not findings:
        return {}
    title = WORKSPACE_SECTION_TITLES.get(section_id, "findings").casefold()
    valid_ids = {finding.finding_id for finding in findings}
    batches = review_batches(findings, max_chars)
    categories: list[str] = []
    drafts: dict[str, _Draft] = {}
    for batch in batches:
        raw = generate(build_rank_prompt(title, _join_blocks(batch)))
        batch_categories, batch_drafts = parse_rank_response(raw, valid_ids)
        for name in batch_categories:
            if name not in categories:
                categories.append(name)
        drafts.update(batch_drafts)
    if len(batches) > 1:
        ordered = sorted(
            findings,
            key=lambda finding: (
                0 if drafts.get(finding.finding_id) and drafts[finding.finding_id].highlight else 1,
                finding.finding_id,
            ),
        )
        lines = []
        for finding in ordered:
            draft = drafts.get(finding.finding_id)
            proposed = draft.category if draft and draft.category else "unassigned"
            highlight = "yes" if draft and draft.highlight else "no"
            lines.append(
                f"{review_block(finding)}\nPROPOSED CATEGORY: {proposed}\nHIGHLIGHT: {highlight}"
            )
        body = "\n\n".join(lines)
        if len(body) > MAX_REVIEW_CHARS:
            body = body[: MAX_REVIEW_CHARS - 48].rstrip() + "\n\n[Findings list truncated]"
        raw = generate(build_rank_prompt(title, body, merge=True))
        merged_categories, merged_drafts = parse_rank_response(raw, valid_ids)
        if merged_drafts:
            categories = merged_categories or categories
            drafts = merged_drafts
    return finalize_ranks(findings, categories, drafts)


def apply_rank_marks(
    workspace: CaseWorkspace,
    section_id: str,
    marks: dict[str, RankMark],
) -> CaseWorkspace:
    """Store category and rank on the existing findings. The finding text stays the same."""
    sections = {key: list(value) for key, value in workspace.sections.items()}
    updated: list[WorkspaceFinding] = []
    for finding in sections.get(section_id, []):
        mark = marks.get(finding.finding_id)
        if mark is None:
            updated.append(finding)
            continue
        metadata = dict(finding.metadata)
        metadata["ranked"] = "1"
        metadata["category_order"] = str(mark.order)
        metadata["category_index"] = str(mark.category_index)
        if mark.highlight_rank:
            metadata["highlight_rank"] = str(mark.highlight_rank)
        else:
            metadata.pop("highlight_rank", None)
        updated.append(replace(finding, subcategory=mark.category, metadata=metadata))
    sections[section_id] = updated
    return CaseWorkspace(
        case_id=workspace.case_id,
        case_name=workspace.case_name,
        sections=sections,
        unsupported_items=list(workspace.unsupported_items),
        issues=list(workspace.issues),
        source_function_ids=list(workspace.source_function_ids),
        analyzed_at=workspace.analyzed_at,
    )
