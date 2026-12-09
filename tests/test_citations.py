import json

from app.citations import (
    build_evidence_units,
    citation_key_for,
    evidence_batches,
    find_passage_in_text,
    format_evidence_context,
    verify_analysis,
    verify_citation,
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
            "memo.docx",
            [(None, "Document doc-2 — DOCX", "The meeting occurred on Monday morning.", False)],
            "/tmp/memo.docx",
            "docx",
        ),
    ]
    return build_evidence_units(records)


def test_evidence_units_preserve_document_and_page_identity() -> None:
    units = sample_units()

    assert units[0].document_id == "doc-1"
    assert units[0].page_number == 1
    assert units[0].citation_key == "DOC:doc-1|PAGE:1"
    assert units[1].page_number is None
    assert units[1].citation_key == "DOC:doc-2|PAGE:NONE"


def test_format_evidence_context_includes_exact_text_and_citation_keys() -> None:
    context = format_evidence_context(sample_units())

    assert "DOCUMENT ID: doc-1" in context
    assert "CITATION KEY: DOC:doc-1|PAGE:1" in context
    assert "EXACT TEXT:" in context
    assert "The light was red at the intersection." in context
    assert "NO RELIABLE PAGE MAPPING" in context


def test_passage_matching_allows_whitespace_differences() -> None:
    matched = find_passage_in_text(
        "The light was   red at the intersection.",
        "Preface. The light was red at the intersection. Closing.",
    )

    assert matched == "The light was red at the intersection."


def test_verify_citation_accepts_exact_source() -> None:
    units = sample_units()
    registry = {unit.citation_key: unit for unit in units}
    by_document = {}
    for unit in units:
        by_document.setdefault(unit.document_id, []).append(unit)

    citation = verify_citation(
        {
            "document_id": "doc-1",
            "document_name": "affidavit.pdf",
            "page_number": 1,
            "quoted_passage": "The light was red at the intersection.",
        },
        registry,
        by_document,
    )

    assert citation.verification_status == "verified"
    assert citation.is_verified is True
    assert citation.document_name == "affidavit.pdf"
    assert citation.page_number == 1


def test_verify_citation_flags_invented_document() -> None:
    units = sample_units()
    registry = {unit.citation_key: unit for unit in units}
    by_document = {}
    for unit in units:
        by_document.setdefault(unit.document_id, []).append(unit)

    citation = verify_citation(
        {
            "document_id": "invented-id",
            "document_name": "fake.pdf",
            "page_number": 99,
            "quoted_passage": "invented quote",
        },
        registry,
        by_document,
    )

    assert citation.verification_status == "document_unverified"
    assert citation.is_verified is False


def test_verify_citation_flags_wrong_page_and_missing_passage() -> None:
    units = sample_units()
    registry = {unit.citation_key: unit for unit in units}
    by_document = {}
    for unit in units:
        by_document.setdefault(unit.document_id, []).append(unit)

    wrong_page = verify_citation(
        {
            "document_id": "doc-1",
            "document_name": "affidavit.pdf",
            "page_number": 9,
            "quoted_passage": "The light was red at the intersection.",
        },
        registry,
        by_document,
    )
    bad_passage = verify_citation(
        {
            "document_id": "doc-1",
            "document_name": "affidavit.pdf",
            "page_number": 1,
            "quoted_passage": "This quotation does not exist in the source.",
        },
        registry,
        by_document,
    )

    assert wrong_page.verification_status == "page_unverified"
    assert bad_passage.verification_status == "passage_unverified"


def test_verify_analysis_distinguishes_quotation_from_summary() -> None:
    units = sample_units()
    payload = {
        "answer_summary": "The signal color is described in the affidavit.",
        "findings": [
            {
                "claim": "The light was red at the intersection.",
                "claim_kind": "quotation",
                "supporting_passage": "The light was red at the intersection.",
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
                "claim": "A witness described the traffic signal color.",
                "claim_kind": "summary",
                "supporting_passage": "The light was red at the intersection.",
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
                "claim": "Liability is clear.",
                "claim_kind": "interpretation",
                "supporting_passage": "",
                "citations": [],
            },
        ],
        "unsupported_or_insufficient": ["Fault cannot be determined from the supplied evidence."],
    }

    analysis = verify_analysis(json.dumps(payload), units)

    assert analysis.parse_status == "structured"
    assert analysis.findings[0].is_verified_fact is True
    assert analysis.findings[0].presentation_label == "Verified quotation"
    assert analysis.findings[1].is_verified_fact is False
    assert "AI-generated summary" in analysis.findings[1].presentation_label
    assert analysis.findings[2].is_verified_fact is False
    assert analysis.findings[2].presentation_label.startswith("Unverified")


def test_verify_analysis_marks_unstructured_response_unverified() -> None:
    analysis = verify_analysis("Free-form answer without citations.", sample_units())

    assert analysis.parse_status == "fallback_unstructured"
    assert analysis.findings[0].is_verified_fact is False
    assert analysis.findings[0].presentation_label.startswith("Unverified")


def test_citation_key_helper() -> None:
    assert citation_key_for("abc", 3) == "DOC:abc|PAGE:3"
    assert citation_key_for("abc", None) == "DOC:abc|PAGE:NONE"


def test_short_pages_stay_in_one_part() -> None:
    units = build_evidence_units(
        [
            (
                "doc",
                "notes.pdf",
                [
                    (1, "page 1", "Page one is short.", False),
                    (2, "page 2", "Page two is short.", False),
                ],
                "/tmp/notes.pdf",
                "pdf",
            )
        ]
    )
    assert len(evidence_batches(units)) == 1


def test_long_document_is_split_into_parts_that_fit() -> None:
    text = "START_MARKER_ALPHA\n\n" + ("paragraph of case text. " * 2000) + "\n\nEND_MARKER_OMEGA"
    assert len(text) > 40000
    units = build_evidence_units(
        [
            (
                "doc-long",
                "brief.docx",
                [(None, "Document brief.docx", text, False)],
                "/tmp/brief.docx",
                "docx",
            )
        ]
    )
    batches = evidence_batches(units)
    assert len(batches) > 1
    rendered = [format_evidence_context(batch, max_chars=None) for batch in batches]
    assert all(len(part) <= 12000 for part in rendered)
    assert "START_MARKER_ALPHA" in rendered[0]
    assert "END_MARKER_OMEGA" in rendered[-1]
    assert "END_MARKER_OMEGA" not in rendered[0]
