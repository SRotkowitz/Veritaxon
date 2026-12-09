from pathlib import Path

from app.analysis import FindingSide
from app.citations import VerifiedCitation
from app.database import Database, Document
from app.workspace import (
    CaseWorkspace,
    WorkspaceFinding,
    clear_case_workspace,
    load_case_workspace,
    ordered_section_items,
    save_case_workspace,
)


def _sample_citation(document_id: str = "doc-a", page: int = 2) -> VerifiedCitation:
    return VerifiedCitation(
        document_id=document_id,
        document_name="affidavit.pdf",
        page_number=page,
        quoted_passage="The defendant arrived at 9:00 a.m.",
        matched_passage="The defendant arrived at 9:00 a.m.",
        citation_key=f"DOC:{document_id}|PAGE:{page}",
        verification_status="verified",
        issues=(),
        storage_location=f"/tmp/{document_id}.pdf",
        file_type="application/pdf",
    )


def _sample_finding(
    finding_id: str,
    section_id: str,
    description: str,
    citation: VerifiedCitation | None = None,
) -> WorkspaceFinding:
    citations = (citation,) if citation is not None else ()
    return WorkspaceFinding(
        finding_id=finding_id,
        section_id=section_id,
        ai_description=description,
        epistemic_status="documented",
        presentation_label="Documented fact",
        is_documented_fact=True,
        origin_label="Verified evidence",
        subcategory="Key events",
        citations=citations,
        issues=(),
        metadata={"source": "test"},
    )


def _seed_case_with_document(database: Database, name: str) -> tuple[int, str]:
    case = database.create_case(name, "Synthetic case")
    document_id = f"doc-{case.id}"
    document = database.add_document(
        Document(
            id=document_id,
            case_id=case.id,
            original_filename=f"{name}.pdf",
            file_type="application/pdf",
            file_size=100,
            storage_location=f"/tmp/{name}.pdf",
            uploaded_at="2026-12-03T00:00:00+00:00",
            processing_status="stored",
            sha256=f"hash-{case.id}",
        )
    )
    database.replace_extracted_text(
        document.id,
        case.id,
        [(1, "page 1", "Sample extracted text for persistence test.", False)],
        status="extracted",
    )
    return case.id, document.id


def test_save_and_reload_workspace_findings(tmp_path: Path) -> None:
    database = Database(tmp_path / "workspace.db")
    database.initialize()
    case_id, document_id = _seed_case_with_document(database, "Case Alpha")

    citation = _sample_citation(document_id=document_id, page=1)
    workspace = CaseWorkspace(
        case_id=case_id,
        case_name="Case Alpha",
        sections={
            "facts": [_sample_finding("f1", "facts", "Arrival time documented.", citation)],
            "timeline": [
                _sample_finding("t1", "timeline", "9:00 a.m. arrival.", citation)
            ],
            "contradictions": [
                _sample_finding("c1", "contradictions", "Time conflict noted.", citation)
            ],
            "gaps": [_sample_finding("g1", "gaps", "Departure time missing.")],
        },
        unsupported_items=["Uncited claim"],
        issues=["Minor validation warning"],
        source_function_ids=["identify", "timeline"],
    )

    save_case_workspace(database, workspace)

    reloaded = load_case_workspace(database, case_id, "Case Alpha")

    assert reloaded.case_id == case_id
    assert reloaded.total_findings() == 4
    assert [item.ai_description for item in reloaded.section_items("facts")] == [
        "Arrival time documented."
    ]
    assert [item.ai_description for item in reloaded.section_items("timeline")] == [
        "9:00 a.m. arrival."
    ]
    assert [item.ai_description for item in reloaded.section_items("contradictions")] == [
        "Time conflict noted."
    ]
    assert [item.ai_description for item in reloaded.section_items("gaps")] == [
        "Departure time missing."
    ]
    assert reloaded.unsupported_items == ["Uncited claim"]
    assert reloaded.issues == ["Minor validation warning"]
    assert reloaded.source_function_ids == ["identify", "timeline"]

    fact = reloaded.section_items("facts")[0]
    assert fact.finding_id == "f1"
    assert fact.is_documented_fact is True
    assert len(fact.citations) == 1
    assert fact.citations[0].document_id == document_id
    assert fact.citations[0].page_number == 1
    assert fact.citations[0].quoted_passage == "The defendant arrived at 9:00 a.m."
    assert fact.citations[0].matched_passage == "The defendant arrived at 9:00 a.m."
    assert fact.citations[0].verification_status == "verified"


def test_workspace_findings_isolated_between_cases(tmp_path: Path) -> None:
    database = Database(tmp_path / "isolation.db")
    database.initialize()
    case_a_id, doc_a = _seed_case_with_document(database, "Case A")
    case_b_id, doc_b = _seed_case_with_document(database, "Case B")

    save_case_workspace(
        database,
        CaseWorkspace(
            case_id=case_a_id,
            case_name="Case A",
            sections={
                "facts": [
                    _sample_finding(
                        "a-fact",
                        "facts",
                        "Only in case A",
                        _sample_citation(doc_a, 3),
                    )
                ],
                "timeline": [],
                "contradictions": [],
                "gaps": [],
            },
            source_function_ids=["identify"],
        ),
    )
    save_case_workspace(
        database,
        CaseWorkspace(
            case_id=case_b_id,
            case_name="Case B",
            sections={
                "facts": [],
                "timeline": [
                    _sample_finding(
                        "b-timeline",
                        "timeline",
                        "Only in case B",
                        _sample_citation(doc_b, 5),
                    )
                ],
                "contradictions": [],
                "gaps": [],
            },
            source_function_ids=["timeline"],
        ),
    )

    loaded_a = load_case_workspace(database, case_a_id, "Case A")
    loaded_b = load_case_workspace(database, case_b_id, "Case B")

    assert loaded_a.total_findings() == 1
    assert loaded_b.total_findings() == 1
    assert loaded_a.section_items("facts")[0].ai_description == "Only in case A"
    assert loaded_b.section_items("timeline")[0].ai_description == "Only in case B"
    assert loaded_a.section_items("timeline") == []
    assert loaded_b.section_items("facts") == []
    assert loaded_a.section_items("facts")[0].citations[0].document_id == doc_a
    assert loaded_b.section_items("timeline")[0].citations[0].document_id == doc_b


def test_clear_workspace_preserves_documents_and_extracted_text(tmp_path: Path) -> None:
    database = Database(tmp_path / "preserve.db")
    database.initialize()
    case_id, document_id = _seed_case_with_document(database, "Preserve Case")

    save_case_workspace(
        database,
        CaseWorkspace(
            case_id=case_id,
            case_name="Preserve Case",
            sections={
                "facts": [_sample_finding("keep-me", "facts", "Temporary finding")],
                "timeline": [],
                "contradictions": [],
                "gaps": [],
            },
        ),
    )
    assert load_case_workspace(database, case_id).total_findings() == 1

    clear_case_workspace(database, case_id)

    cleared = load_case_workspace(database, case_id, "Preserve Case")
    assert cleared.total_findings() == 0
    assert cleared.unsupported_items == []
    assert cleared.issues == []

    documents = database.list_documents(case_id)
    assert len(documents) == 1
    assert documents[0].id == document_id
    extracted = database.list_extracted_text(document_id)
    assert len(extracted) == 1
    assert extracted[0].text_content.startswith("Sample extracted text")


def test_replace_workspace_updates_existing_findings(tmp_path: Path) -> None:
    database = Database(tmp_path / "replace.db")
    database.initialize()
    case_id, document_id = _seed_case_with_document(database, "Replace Case")

    save_case_workspace(
        database,
        CaseWorkspace(
            case_id=case_id,
            case_name="Replace Case",
            sections={
                "facts": [_sample_finding("old", "facts", "Old fact")],
                "timeline": [],
                "contradictions": [],
                "gaps": [],
            },
            source_function_ids=["identify"],
        ),
    )
    save_case_workspace(
        database,
        CaseWorkspace(
            case_id=case_id,
            case_name="Replace Case",
            sections={
                "facts": [],
                "timeline": [
                    _sample_finding(
                        "new",
                        "timeline",
                        "Updated timeline",
                        _sample_citation(document_id, 2),
                    )
                ],
                "contradictions": [],
                "gaps": [],
            },
            source_function_ids=["timeline"],
        ),
    )

    reloaded = load_case_workspace(database, case_id)
    assert reloaded.total_findings() == 1
    assert reloaded.section_items("facts") == []
    assert reloaded.section_items("timeline")[0].ai_description == "Updated timeline"
    assert reloaded.source_function_ids == ["timeline"]


def test_schema_version_includes_workspace_tables(tmp_path: Path) -> None:
    database = Database(tmp_path / "schema.db")
    database.initialize()

    assert database.get_schema_version() == 6
    with database.connect() as connection:
        tables = {
            str(row["name"])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
    assert "workspace_findings" in tables
    assert "workspace_finding_citations" in tables
    assert "workspace_case_meta" in tables


def test_contradiction_sides_explanation_and_review_round_trip(tmp_path: Path) -> None:
    database = Database(tmp_path / "sides.db")
    database.initialize()
    case_id, document_id = _seed_case_with_document(database, "Sides")
    left = _sample_citation(document_id=document_id, page=1)
    right = _sample_citation(document_id="doc-b", page=4)
    finding = WorkspaceFinding(
        finding_id="c1",
        section_id="contradictions",
        ai_description="The accounts differ.",
        epistemic_status="inference",
        presentation_label="Inference (sourced)",
        is_documented_fact=False,
        origin_label="Sourced inference",
        subcategory="",
        citations=(left, right),
        issues=(),
        explanation="Each side quotes a different color.",
        finding_type="contradiction",
        review_state="kept",
        sides=(
            FindingSide(claim="Light was red", citations=(left,)),
            FindingSide(claim="Light was green", citations=(right,)),
        ),
    )
    save_case_workspace(
        database,
        CaseWorkspace(case_id=case_id, case_name="Sides", sections={"contradictions": [finding]}),
    )
    reloaded = load_case_workspace(database, case_id).section_items("contradictions")[0]
    assert reloaded.explanation == "Each side quotes a different color."
    assert reloaded.finding_type == "contradiction"
    assert reloaded.review_state == "kept"
    assert [side.claim for side in reloaded.sides] == ["Light was red", "Light was green"]
    assert reloaded.sides[1].citations[0].page_number == 4
    assert database.set_finding_review(case_id, "c1", "set_aside") is True
    assert load_case_workspace(database, case_id).section_items("contradictions")[0].review_state == "set_aside"
    assert database.set_finding_human_verification(case_id, "c1", "confirmed") is True
    checked = load_case_workspace(database, case_id).section_items("contradictions")[0]
    assert checked.human_verification == "confirmed"
    assert checked.review_state == "set_aside"
    assert checked.citations[0].verification_status == "verified"
    save_case_workspace(
        database,
        CaseWorkspace(case_id=case_id, case_name="Sides", sections={"contradictions": [checked]}),
    )
    kept = load_case_workspace(database, case_id).section_items("contradictions")[0]
    assert kept.human_verification == "confirmed"
    assert kept.review_state == "set_aside"
    assert database.set_finding_human_verification(case_id, "missing", "inaccurate") is False


def test_timeline_events_sort_by_date(tmp_path: Path) -> None:
    database = Database(tmp_path / "dates.db")
    database.initialize()
    case_id, document_id = _seed_case_with_document(database, "Dates")
    citation = _sample_citation(document_id=document_id, page=1)

    def event(finding_id: str, when: str, text: str) -> WorkspaceFinding:
        row = _sample_finding(finding_id, "timeline", text, citation)
        return WorkspaceFinding(
            finding_id=row.finding_id,
            section_id="timeline",
            ai_description=row.ai_description,
            epistemic_status=row.epistemic_status,
            presentation_label=row.presentation_label,
            is_documented_fact=row.is_documented_fact,
            origin_label=row.origin_label,
            subcategory=row.subcategory,
            citations=row.citations,
            issues=row.issues,
            metadata={"date_or_sequence": when, "event": text},
            finding_type="timeline",
        )

    save_case_workspace(
        database,
        CaseWorkspace(
            case_id=case_id,
            case_name="Dates",
            sections={
                "timeline": [
                    event("late", "December 2, 2024", "Later"),
                    event("undated", "sometime", "Unknown"),
                    event("early", "2024-03-03", "Earlier"),
                ]
            },
        ),
    )
    ordered = ordered_section_items(load_case_workspace(database, case_id), "timeline")
    assert [item.finding_id for item in ordered] == ["early", "late", "undated"]
