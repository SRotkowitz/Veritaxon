import json

from app.analysis import validate_analysis_response
from app.citations import build_evidence_units
from app.workspace import (
    WORKSPACE_SECTION_ORDER,
    WORKSPACE_SECTION_TITLES,
    cited_finding_blocks,
    cited_finding_contexts,
    empty_workspace,
    filter_workspace_findings,
    merge_analysis_result,
    source_viewer_payload,
    workspace_section_summary,
)


def sample_units():
    records = [
        (
            "doc-1",
            "affidavit.pdf",
            [(1, "Document doc-1 — Page 1", "The light was red at the intersection.", False)],
            "/tmp/affidavit.pdf",
            "pdf",
        ),
        (
            "doc-2",
            "report.pdf",
            [(2, "Document doc-2 — Page 2", "The light was green at the intersection.", False)],
            "/tmp/report.pdf",
            "pdf",
        ),
    ]
    return build_evidence_units(records)


def test_workspace_section_titles_cover_required_areas() -> None:
    assert WORKSPACE_SECTION_ORDER == ("facts", "timeline", "contradictions", "gaps")
    assert WORKSPACE_SECTION_TITLES["facts"] == "Key facts"
    assert WORKSPACE_SECTION_TITLES["timeline"] == "Timeline"
    assert WORKSPACE_SECTION_TITLES["contradictions"] == "Contradictions"
    assert WORKSPACE_SECTION_TITLES["gaps"] == "Gaps & missing information"


def test_merge_identify_and_timeline_into_workspace() -> None:
    units = sample_units()
    workspace = empty_workspace(case_id=7, case_name="Demo")

    identify_payload = {
        "facts": [
            {
                "text": "The light was red at the intersection.",
                "epistemic_status": "documented_fact",
                "citations": [
                    {
                        "document_id": "doc-1",
                        "document_name": "affidavit.pdf",
                        "page_number": 1,
                        "quoted_passage": "The light was red at the intersection.",
                    }
                ],
            }
        ],
        "dates": [],
        "events": [],
        "people": [],
        "statements": [],
        "unsupported_or_insufficient": [],
    }
    identify = validate_analysis_response("identify", json.dumps(identify_payload), units)
    workspace = merge_analysis_result(workspace, identify)

    timeline_payload = {
        "timeline": [
            {
                "date_or_sequence": "Event sequence 1",
                "event": "Signal described as red",
                "epistemic_status": "documented_fact",
                "citations": [
                    {
                        "document_id": "doc-1",
                        "document_name": "affidavit.pdf",
                        "page_number": 1,
                        "quoted_passage": "The light was red at the intersection.",
                    }
                ],
            }
        ],
        "unsupported_or_insufficient": [],
    }
    timeline = validate_analysis_response("timeline", json.dumps(timeline_payload), units)
    workspace = merge_analysis_result(workspace, timeline)

    summary = workspace_section_summary(workspace)
    assert summary["facts"] == 1
    assert summary["timeline"] == 1
    assert workspace.section_items("facts")[0].origin_label == "Verified evidence"
    assert workspace.section_items("facts")[0].evidence_excerpts
    assert "identify" in workspace.source_function_ids
    assert "timeline" in workspace.source_function_ids


def test_merge_contradictions_and_gaps_distinguish_ai_origin() -> None:
    units = sample_units()
    workspace = empty_workspace()

    contradictions_payload = {
        "contradictions": [
            {
                "description": "Signal color accounts differ",
                "epistemic_status": "inference",
                "sides": [
                    {
                        "claim": "Red",
                        "citations": [
                            {
                                "document_id": "doc-1",
                                "document_name": "affidavit.pdf",
                                "page_number": 1,
                                "quoted_passage": "The light was red at the intersection.",
                            }
                        ],
                    },
                    {
                        "claim": "Green",
                        "citations": [
                            {
                                "document_id": "doc-2",
                                "document_name": "report.pdf",
                                "page_number": 2,
                                "quoted_passage": "The light was green at the intersection.",
                            }
                        ],
                    },
                ],
            }
        ],
        "unsupported_or_insufficient": [],
    }
    gaps_payload = {
        "gaps": [
            {
                "description": "No witness list is present.",
                "gap_type": "missing_information",
                "epistemic_status": "uncertainty",
                "related_citations": [],
            }
        ],
        "unsupported_or_insufficient": [],
    }

    workspace = merge_analysis_result(
        workspace,
        validate_analysis_response("contradictions", json.dumps(contradictions_payload), units),
    )
    workspace = merge_analysis_result(
        workspace,
        validate_analysis_response("gaps", json.dumps(gaps_payload), units),
    )

    contradiction = workspace.section_items("contradictions")[0]
    gap = workspace.section_items("gaps")[0]
    assert contradiction.is_documented_fact is False
    assert contradiction.origin_label == "Sourced inference"
    assert gap.epistemic_status == "uncertainty"
    assert gap.origin_label == "Uncertainty / gap"


def test_filter_workspace_findings() -> None:
    units = sample_units()
    workspace = empty_workspace()
    payload = {
        "facts": [
            {
                "text": "The light was red at the intersection.",
                "epistemic_status": "documented_fact",
                "citations": [
                    {
                        "document_id": "doc-1",
                        "document_name": "affidavit.pdf",
                        "page_number": 1,
                        "quoted_passage": "The light was red at the intersection.",
                    }
                ],
            }
        ],
        "dates": [],
        "events": [],
        "people": [],
        "statements": [],
        "unsupported_or_insufficient": [],
    }
    workspace = merge_analysis_result(
        workspace,
        validate_analysis_response("identify", json.dumps(payload), units),
    )
    findings = workspace.section_items("facts")
    assert len(filter_workspace_findings(findings, "red")) == 1
    assert filter_workspace_findings(findings, "airplane") == []


def test_source_viewer_payload_links_citation() -> None:
    units = sample_units()
    citation = units[0]
    from app.citations import VerifiedCitation

    verified = VerifiedCitation(
        document_id=citation.document_id,
        document_name=citation.document_name,
        page_number=citation.page_number,
        quoted_passage=citation.text_content,
        matched_passage=citation.text_content,
        citation_key=citation.citation_key,
        verification_status="verified",
        issues=tuple(),
        storage_location=citation.storage_location,
        file_type=citation.file_type,
    )
    payload = source_viewer_payload(verified, units)
    assert payload["document_id"] == "doc-1"
    assert payload["page_number"] == 1
    assert payload["page_text"] == citation.text_content


def test_prompts_forbid_legal_opinions() -> None:
    from app.analysis import build_analysis_prompt

    prompt = build_analysis_prompt("identify", "EVIDENCE")
    assert "legal opinions" in prompt.lower()
    assert "litigation strategy" in prompt.lower()


def test_wrong_document_citation_not_shown_as_verified_fact_or_excerpt() -> None:
    units = build_evidence_units(
        [
            (
                "police",
                "police_report.pdf",
                [
                    (
                        1,
                        "page 1",
                        "Officer: Sam Rivera\nThe traffic light was green.",
                        False,
                    )
                ],
                "/tmp/police_report.pdf",
                "pdf",
            ),
            (
                "timeline",
                "incident_timeline.pdf",
                [
                    (
                        1,
                        "page 1",
                        "5:18 PM - Officer Sam Rivera arrived.",
                        False,
                    )
                ],
                "/tmp/incident_timeline.pdf",
                "pdf",
            ),
        ]
    )
    payload = {
        "facts": [],
        "dates": [],
        "events": [],
        "people": [
            {
                "text": "Sam Rivera",
                "epistemic_status": "documented_fact",
                "citations": [
                    {
                        "document_id": "police",
                        "document_name": "police_report.pdf",
                        "page_number": 1,
                        "quoted_passage": "Officer Sam Rivera arrived.",
                    }
                ],
            }
        ],
        "statements": [],
        "unsupported_or_insufficient": [],
    }
    workspace = merge_analysis_result(
        empty_workspace(1, "Test1"),
        validate_analysis_response("identify", json.dumps(payload), units),
    )
    finding = workspace.section_items("facts")[0]
    assert finding.is_documented_fact is False
    assert finding.epistemic_status != "documented_fact"
    assert finding.presentation_label.startswith("Unverified")
    assert finding.evidence_excerpts == ()
    assert "Officer Sam Rivera arrived." not in finding.evidence_excerpts
    assert cited_finding_blocks(workspace.section_items("facts")) == []


def test_cited_findings_keep_the_page_and_split_before_the_cap() -> None:
    units = sample_units()
    passage = "The light was red at the intersection."
    payload = {
        "facts": [
            {
                "text": "The signal was red.",
                "epistemic_status": "documented_fact",
                "citations": [
                    {
                        "document_id": "doc-1",
                        "document_name": "affidavit.pdf",
                        "page_number": 1,
                        "quoted_passage": passage,
                    }
                ],
            }
        ],
        "dates": [
            {
                "text": "A date without a source.",
                "epistemic_status": "uncertainty",
                "citations": [],
            }
        ],
        "events": [],
        "people": [],
        "statements": [],
        "unsupported_or_insufficient": [],
    }
    workspace = merge_analysis_result(
        empty_workspace(1, "Cited"),
        validate_analysis_response("identify", json.dumps(payload), units),
    )
    blocks = cited_finding_blocks(workspace.section_items("facts"))
    assert len(blocks) == 1
    assert "DOCUMENT ID: doc-1" in blocks[0]
    assert "LOCATION: PAGE 1" in blocks[0]
    assert passage in blocks[0]
    assert "A date without a source." not in blocks[0]

    long_findings = []
    for finding in workspace.section_items("facts"):
        long_findings.extend([finding] * 6)
    contexts = cited_finding_contexts(long_findings, max_chars=500)
    assert len(contexts) > 1
    assert all(len(context) <= 500 or context.count("DOCUMENT ID:") == 1 for context in contexts)
