import json
from dataclasses import replace

from app.citations import VerifiedCitation
from app.organize import (
    apply_rank_marks,
    finalize_ranks,
    parse_rank_response,
    rank_section,
    review_batches,
)
from app.workspace import CaseWorkspace, WorkspaceFinding


def _finding(finding_id: str, text: str, *, documented: bool = True) -> WorkspaceFinding:
    citation = VerifiedCitation(
        document_id="doc-1",
        document_name="memo.txt",
        page_number=1,
        quoted_passage=text,
        matched_passage=text,
        citation_key="DOC:doc-1|PAGE:1",
        verification_status="verified",
        issues=tuple(),
    )
    return WorkspaceFinding(
        finding_id=finding_id,
        section_id="facts",
        ai_description=text,
        epistemic_status="documented_fact" if documented else "uncertainty",
        presentation_label="Documented fact" if documented else "Uncertainty / evidentiary gap",
        is_documented_fact=documented,
        origin_label="Verified evidence" if documented else "Uncertainty / gap",
        subcategory="",
        citations=(citation,) if documented else tuple(),
        issues=tuple(),
    )


def test_review_batches_keep_each_call_within_the_cap() -> None:
    findings = [_finding(f"id-{index}", f"Finding number {index} about the payment.") for index in range(12)]
    batches = review_batches(findings, max_chars=180)
    assert len(batches) > 1
    assert [finding.finding_id for batch in batches for finding in batch] == [finding.finding_id for finding in findings]


def test_finalize_keeps_six_categories_and_five_unique_highlights() -> None:
    findings = [_finding(f"id-{index}", f"Distinct point {index}.") for index in range(8)]
    findings.append(_finding("dup", "Distinct point 0."))
    categories = [f"Group {index}" for index in range(8)]
    drafts_raw = {
        "categories": categories,
        "assignments": [
            {
                "id": finding.finding_id,
                "category": categories[index % 8],
                "order": index + 1,
                "highlight": True,
            }
            for index, finding in enumerate(findings)
        ],
    }
    names, drafts = parse_rank_response(json.dumps(drafts_raw), {finding.finding_id for finding in findings})
    marks = finalize_ranks(findings, names, drafts)
    used = {mark.category for mark in marks.values()}
    assert len(used) <= 6
    highlights = [mark for mark in marks.values() if mark.highlight_rank]
    assert len(highlights) == 5
    assert marks["id-0"].highlight_rank
    assert marks["dup"].highlight_rank == 0
    assert marks["id-0"].category == marks["dup"].category or marks["dup"].category in used


def test_rank_section_merges_batches_without_changing_the_finding_text() -> None:
    findings = [_finding(f"id-{index}", f"Point {index} about the contract amount.") for index in range(3)]
    findings[0] = replace(findings[0], finding_type="person", explanation="The passage names the party.")
    prompts = []

    def generate(prompt: str) -> str:
        prompts.append(prompt)
        ids = [line[4:].strip() for line in prompt.splitlines() if line.startswith("ID: ")]
        return json.dumps(
            {
                "categories": ["Payments"],
                "assignments": [
                    {"id": finding_id, "category": "Payments", "order": index, "highlight": index == 1}
                    for index, finding_id in enumerate(ids, start=1)
                ],
            }
        )

    marks = rank_section(findings, generate, "facts", max_chars=150)
    assert len(prompts) > 1
    assert prompts[-1].startswith("Rank these findings")
    workspace = apply_rank_marks(
        CaseWorkspace(case_id=1, case_name="Matter", sections={"facts": findings}),
        "facts",
        marks,
    )
    saved = workspace.section_items("facts")
    assert [finding.ai_description for finding in saved] == [finding.ai_description for finding in findings]
    assert {finding.subcategory for finding in saved} == {"Payments"}
    assert sum(1 for finding in saved if finding.metadata.get("highlight_rank")) <= 5
    assert all(finding.metadata.get("ranked") == "1" for finding in saved)
    person = next(finding for finding in saved if finding.finding_id == "id-0")
    assert person.finding_type == "person"
    assert person.explanation == "The passage names the party."
