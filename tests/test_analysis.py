import json

from app.ai_service import choose_default_model
from app.analysis import (
    ANALYSIS_FUNCTIONS,
    build_analysis_prompt,
    validate_analysis_response,
)
from app.citations import build_evidence_units


def sample_units():
    records = [
        (
            "doc-1",
            "affidavit.pdf",
            [(1, "Document doc-1 — Page 1", "The light was red at the intersection on March 3, 2024.", False)],
            "/tmp/affidavit.pdf",
            "pdf",
        ),
        (
            "doc-2",
            "report.pdf",
            [(1, "Document doc-2 — Page 1", "The light was green at the intersection on March 3, 2024.", False)],
            "/tmp/report.pdf",
            "pdf",
        ),
    ]
    return build_evidence_units(records)


def test_choose_default_model_prefers_qwen25() -> None:
    available = ["gemma4:12b", "qwen3.5:9b", "qwen2.5:7b"]
    assert choose_default_model(available) == "qwen2.5:7b"


def test_choose_default_model_falls_back_to_qwen_family() -> None:
    available = ["gemma4:12b", "qwen3.5:9b"]
    assert choose_default_model(available) == "qwen3.5:9b"


def test_truncated_identify_keeps_completed_items() -> None:
    raw = (
        '{"facts":[{"text":"The buyer signed.","epistemic_status":"uncertainty","citations":[]},'
        '{"text":"INCOMP'
    )
    result = validate_analysis_response("identify", raw, [])
    assert result.parse_status == "structured"
    texts = [item.text for section in result.sections for item in section.items]
    assert texts == ["The buyer signed."]


def test_all_analysis_functions_have_prompts() -> None:
    context = "DOCUMENT ID: doc-1\nEXACT TEXT:\nHello"
    for function_id in ANALYSIS_FUNCTIONS:
        prompt = build_analysis_prompt(function_id, context)
        assert "Return ONLY valid JSON" in prompt
        assert "at most 8 items" in prompt
        assert "Never fabricate evidence" in prompt
        assert "DOCUMENT ID: doc-1" in prompt


def test_validate_organize_requires_sources_for_documented_facts() -> None:
    payload = {
        "categories": [
            {
                "name": "Traffic",
                "items": [
                    {
                        "text": "The light was red at the intersection on March 3, 2024.",
                        "epistemic_status": "documented_fact",
                        "citations": [
                            {
                                "document_id": "doc-1",
                                "document_name": "affidavit.pdf",
                                "page_number": 1,
                                "quoted_passage": "The light was red at the intersection on March 3, 2024.",
                            }
                        ],
                    },
                    {
                        "text": "Liability is obvious.",
                        "epistemic_status": "documented_fact",
                        "citations": [],
                    },
                ],
            }
        ],
        "unsupported_or_insufficient": [],
    }

    result = validate_analysis_response("organize", json.dumps(payload), sample_units())

    assert result.parse_status == "structured"
    assert result.sections[0].items[0].is_documented_fact is True
    assert result.sections[0].items[1].is_documented_fact is False
    assert result.sections[0].items[1].epistemic_status != "documented_fact"
    assert result.sections[0].items[1].presentation_label.startswith("Unverified")


def test_validate_timeline_and_contradictions() -> None:
    payload = {
        "timeline": [
            {
                "date_or_sequence": "2024-03-03",
                "event": "Signal color described as red",
                "epistemic_status": "documented_fact",
                "citations": [
                    {
                        "document_id": "doc-1",
                        "document_name": "affidavit.pdf",
                        "page_number": 1,
                        "quoted_passage": "The light was red at the intersection on March 3, 2024.",
                    }
                ],
            }
        ],
        "unsupported_or_insufficient": [],
    }
    timeline = validate_analysis_response("timeline", json.dumps(payload), sample_units())
    assert timeline.sections[0].items[0].is_documented_fact is True

    contradiction_payload = {
        "contradictions": [
            {
                "description": "Conflicting signal color accounts",
                "epistemic_status": "documented_fact",
                "sides": [
                    {
                        "claim": "Light was red",
                        "citations": [
                            {
                                "document_id": "doc-1",
                                "document_name": "affidavit.pdf",
                                "page_number": 1,
                                "quoted_passage": "The light was red at the intersection on March 3, 2024.",
                            }
                        ],
                    },
                    {
                        "claim": "Light was green",
                        "citations": [
                            {
                                "document_id": "doc-2",
                                "document_name": "report.pdf",
                                "page_number": 1,
                                "quoted_passage": "The light was green at the intersection on March 3, 2024.",
                            }
                        ],
                    },
                ],
            }
        ],
        "unsupported_or_insufficient": [],
    }
    contradictions = validate_analysis_response(
        "contradictions",
        json.dumps(contradiction_payload),
        sample_units(),
    )
    item = contradictions.sections[0].items[0]
    assert item.is_documented_fact is False
    assert item.epistemic_status == "inference"
    assert item.text == "Conflicting signal color accounts"
    assert len(item.citations) == 2
    assert [side.claim for side in item.sides] == ["Light was red", "Light was green"]
    assert item.sides[0].citations[0].document_id == "doc-1"
    assert item.sides[1].citations[0].document_id == "doc-2"


def test_validate_gaps_are_uncertainties() -> None:
    payload = {
        "gaps": [
            {
                "description": "No witness identity is established.",
                "gap_type": "missing_information",
                "epistemic_status": "uncertainty",
                "related_citations": [],
            }
        ],
        "unsupported_or_insufficient": ["Need a witness list."],
    }
    result = validate_analysis_response("gaps", json.dumps(payload), sample_units())
    assert result.sections[0].items[0].epistemic_status == "uncertainty"
    assert result.sections[0].items[0].is_documented_fact is False
    assert result.unsupported_items == ("Need a witness list.",)


def test_invalid_json_is_not_shown_as_verified() -> None:
    result = validate_analysis_response("identify", "not json", sample_units())
    assert result.parse_status == "fallback_unstructured"
    assert result.sections[0].items[0].is_documented_fact is False


def test_sam_rivera_wrong_document_citation_is_not_documented_fact() -> None:
    """Regression: passage from timeline cited against police report must not be a fact."""
    units = build_evidence_units(
        [
            (
                "police",
                "police_report.pdf",
                [
                    (
                        1,
                        "Document police — Page 1",
                        "Police Report\nDate: March 3, 2024\nOfficer: Sam Rivera\n"
                        "Statement: The traffic light was green when the blue sedan entered the intersection.\n"
                        "Person mentioned: Alex Kim was listed as a passenger.",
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
                        "Document timeline — Page 1",
                        "Incident Chronology\n"
                        "4:50 PM - Jordan Lee left work.\n"
                        "5:02 PM - Collision reported at Oak and 5th.\n"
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

    result = validate_analysis_response("identify", json.dumps(payload), units)
    people = next(section for section in result.sections if section.title == "People")
    item = people.items[0]

    assert item.is_documented_fact is False
    assert item.epistemic_status != "documented_fact"
    assert item.presentation_label.startswith("Unverified")
    assert item.citations
    assert all(not citation.is_verified for citation in item.citations)
    assert item.citations[0].verification_status == "passage_unverified"


def test_findings_pass_prompts_keep_the_document_limits() -> None:
    context = "DOCUMENT ID: doc-1\nLOCATION: PAGE 1\nEXACT TEXT:\nThe light was red."
    timeline = build_analysis_prompt("timeline", context, source="findings")
    gaps = build_analysis_prompt("gaps", context, source="findings")
    documents = build_analysis_prompt("timeline", context)
    assert "FINDINGS ALREADY EXTRACTED" in timeline
    assert "not a timeline event" in timeline
    assert "Do not invent an event." in timeline
    assert "does not contain every gap" in gaps
    assert "Do not invent a gap" in gaps
    assert "EVIDENCE:" in documents
    assert "not a timeline event" not in documents
    try:
        build_analysis_prompt("identify", context, source="findings")
    except ValueError as exc:
        assert "timeline and gaps" in str(exc)
    else:
        raise AssertionError("identify must keep reading the documents")


def test_findings_timeline_quote_is_checked_against_the_page() -> None:
    units = sample_units()
    copied = {
        "timeline": [
            {
                "date_or_sequence": "March 3, 2024",
                "event": "The signal was red.",
                "epistemic_status": "documented_fact",
                "citations": [
                    {
                        "document_id": "doc-1",
                        "document_name": "affidavit.pdf",
                        "page_number": 1,
                        "quoted_passage": "The light was red at the intersection on March 3, 2024.",
                    }
                ],
            }
        ],
        "unsupported_or_insufficient": [],
    }
    invented = {
        "timeline": [
            {
                "date_or_sequence": "March 3, 2024",
                "event": "The driver fled.",
                "epistemic_status": "documented_fact",
                "citations": [
                    {
                        "document_id": "doc-1",
                        "document_name": "affidavit.pdf",
                        "page_number": 1,
                        "quoted_passage": "The driver fled the scene.",
                    }
                ],
            }
        ],
        "unsupported_or_insufficient": [],
    }
    accepted = validate_analysis_response("timeline", json.dumps(copied), units)
    rejected = validate_analysis_response("timeline", json.dumps(invented), units)
    assert accepted.sections[0].items[0].citations[0].verification_status == "verified"
    assert accepted.sections[0].items[0].citations[0].matched_passage.startswith("The light was red")
    assert rejected.sections[0].items[0].citations[0].verification_status == "passage_unverified"
    assert rejected.sections[0].items[0].is_documented_fact is False
