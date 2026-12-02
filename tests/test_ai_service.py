import json
import urllib.error

import pytest

from app.ai_service import (
    OllamaError,
    OllamaGenerationError,
    OllamaModelMissingError,
    OllamaService,
    OllamaUnavailableError,
    build_evidence_prompt,
    build_evidence_context,
    MAX_EVIDENCE_CHARS,
)


def test_build_evidence_prompt_is_grounded() -> None:
    prompt = build_evidence_prompt(
        "What happened?",
        "[PAGE A-1] A witness stated: The light was red.",
    )

    assert "Never invent facts" in prompt
    assert "insufficient" in prompt.lower()
    assert "[PAGE A-1]" in prompt


def test_build_evidence_prompt_requires_question() -> None:
    with pytest.raises(OllamaGenerationError):
        build_evidence_prompt("   ", "Synthetic evidence")


def test_service_rejects_non_local_host() -> None:
    with pytest.raises(OllamaError, match="Only the local"):
        OllamaService("https://example.invalid")


def test_default_generation_timeout_is_bounded() -> None:
    service = OllamaService()
    assert service.timeout_seconds == 600


def test_generate_requires_approved_model(monkeypatch) -> None:
    service = OllamaService()

    with pytest.raises(OllamaModelMissingError):
        service.generate("external-model", "question")


def test_available_model_check(monkeypatch) -> None:
    service = OllamaService()
    monkeypatch.setattr(service, "available_models", lambda: ["qwen3.5:9b"])

    with pytest.raises(OllamaModelMissingError, match="gemma4:12b"):
        service.generate("gemma4:12b", "question")


def test_build_evidence_context_preserves_pdf_page() -> None:
    records = [(1, "Document synthetic.pdf — Page 1", "A synthetic witness stated that the light was red.")]
    context = build_evidence_context([("doc-1", "synthetic.pdf", records)])

    assert "DOCUMENT: synthetic.pdf" in context
    assert "LOCATION: PAGE 1" in context
    assert "Document synthetic.pdf — Page 1" in context


def test_build_evidence_context_marks_docx_without_page() -> None:
    records = [(None, "Document synthetic.docx — DOCX (no reliable page mapping)", "Paragraph one")]
    context = build_evidence_context([("doc-2", "synthetic.docx", records)])

    assert "NO RELIABLE PAGE MAPPING" in context
    assert "synthetic.docx" in context


def test_build_evidence_context_limit() -> None:
    records = [(1, "Document synthetic.pdf — Page 1", "A" * (MAX_EVIDENCE_CHARS + 100))]
    context = build_evidence_context([("doc-1", "synthetic.pdf", records)])

    assert len(context) <= MAX_EVIDENCE_CHARS


def test_evidence_prompt_requires_insufficient_evidence_acknowledgment() -> None:
    prompt = build_evidence_prompt("What is proved?", "[PAGE A-1] A synthetic statement.")

    assert "only the supplied evidence" in prompt.lower()
    assert "insufficient" in prompt.lower()
    assert "invent" in prompt.lower()
