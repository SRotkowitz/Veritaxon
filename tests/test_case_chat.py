from pathlib import Path

from app.case_chat import append_exchange, clear_chat, load_chat, save_chat


def test_chat_round_trip(tmp_path: Path) -> None:
    messages = append_exchange(
        [],
        question="What are the key dates?",
        answer="March 3, 2024 appears in the affidavit.",
        model="test-model",
        citations=[{"document_name": "affidavit.pdf", "page_number": 1}],
        issues=[],
    )
    save_chat(tmp_path, 42, messages)
    loaded = load_chat(tmp_path, 42)
    assert len(loaded) == 2
    assert loaded[0].role == "user"
    assert loaded[1].role == "assistant"
    assert loaded[1].citations[0]["document_name"] == "affidavit.pdf"
    clear_chat(tmp_path, 42)
    assert load_chat(tmp_path, 42) == []


def test_load_missing_case_returns_empty(tmp_path: Path) -> None:
    assert load_chat(tmp_path, 999) == []
    assert load_chat(tmp_path, None) == []
