import json
import urllib.error

import pytest

from app.ai_service import (
    OllamaError,
    OllamaGenerationError,
    OllamaModelMissingError,
    OllamaService,
    OllamaTimeoutError,
    build_evidence_prompt,
    build_evidence_context,
    choose_default_model,
    MAX_EVIDENCE_CHARS,
)


def test_build_evidence_prompt_is_grounded() -> None:
    prompt = build_evidence_prompt(
        "What happened?",
        "[PAGE A-1] A witness stated: The light was red.",
    )

    assert "Never invent document names" in prompt
    assert "insufficient" in prompt.lower()
    assert "[PAGE A-1]" in prompt
    assert "Return ONLY valid JSON" in prompt


def test_build_evidence_prompt_requires_question() -> None:
    with pytest.raises(OllamaGenerationError):
        build_evidence_prompt("   ", "Synthetic evidence")


def test_service_rejects_non_local_host() -> None:
    with pytest.raises(OllamaError, match="Only the local"):
        OllamaService("https://example.invalid")


def test_service_allows_localhost_and_loopback() -> None:
    assert OllamaService("http://localhost:11434").host == "http://localhost:11434"
    assert OllamaService("http://127.0.0.1:11434").host == "http://127.0.0.1:11434"


def test_default_generation_timeout_is_bounded() -> None:
    service = OllamaService()
    assert service.timeout_seconds == 600


def test_generate_enforces_total_deadline_on_slow_stream(monkeypatch) -> None:
    """urlopen per-read timeouts must not allow unbounded streaming past timeout_seconds."""
    service = OllamaService(timeout_seconds=1)
    monkeypatch.setattr(service, "available_models", lambda: ["qwen3.5:9b"])

    class _SlowStream:
        def __init__(self) -> None:
            self.calls = 0
            self.fp = type("FP", (), {"raw": type("Raw", (), {"_sock": self})()})()

        def settimeout(self, _seconds: float) -> None:
            return None

        def readline(self) -> bytes:
            self.calls += 1
            import time

            time.sleep(0.35)
            # Keep streaming forever unless the client enforces a wall-clock deadline.
            return json.dumps({"response": "x", "done": False}).encode("utf-8") + b"\n"

        def __enter__(self) -> "_SlowStream":
            return self

        def __exit__(self, exc_type, exc, tb) -> None:
            return None

    monkeypatch.setattr(
        "app.ai_service.urllib.request.urlopen",
        lambda *args, **kwargs: _SlowStream(),
    )

    with pytest.raises(OllamaTimeoutError, match="timeout"):
        service.generate("qwen3.5:9b", "Return JSON about gaps.")


def test_generate_caps_output_tokens(monkeypatch) -> None:
    service = OllamaService()
    monkeypatch.setattr(service, "available_models", lambda: ["qwen3.5:9b"])
    captured = {}

    class _Done:
        def readline(self) -> bytes:
            if captured.get("read"):
                return b""
            captured["read"] = True
            return json.dumps({"response": "{}", "done": True}).encode("utf-8") + b"\n"

        def settimeout(self, _seconds: float) -> None:
            return None

        def __enter__(self) -> "_Done":
            return self

        def __exit__(self, exc_type, exc, tb) -> None:
            return None

        @property
        def fp(self) -> object:
            return type("FP", (), {"raw": type("Raw", (), {"_sock": self})()})()

    def _open(request, timeout=0):
        captured["body"] = json.loads(request.data.decode("utf-8"))
        return _Done()

    monkeypatch.setattr("app.ai_service.urllib.request.urlopen", _open)
    service.generate("qwen3.5:9b", "Return JSON.")
    assert captured["body"]["think"] is False
    assert captured["body"]["options"]["num_predict"] == 4096
    assert "num_ctx" not in captured["body"]["options"]


def test_generate_sends_context_length_only_when_requested(monkeypatch) -> None:
    service = OllamaService()
    monkeypatch.setattr(service, "available_models", lambda: ["qwen3.5:9b"])
    captured = {}

    class _Done:
        def readline(self) -> bytes:
            if captured.get("read"):
                return b""
            captured["read"] = True
            return json.dumps({"response": "{}", "done": True}).encode("utf-8") + b"\n"

        def settimeout(self, _seconds: float) -> None:
            return None

        def __enter__(self) -> "_Done":
            return self

        def __exit__(self, exc_type, exc, tb) -> None:
            return None

        @property
        def fp(self) -> object:
            return type("FP", (), {"raw": type("Raw", (), {"_sock": self})()})()

    def _open(request, timeout=0):
        captured["body"] = json.loads(request.data.decode("utf-8"))
        captured["read"] = False
        return _Done()

    monkeypatch.setattr("app.ai_service.urllib.request.urlopen", _open)
    service.generate("qwen3.5:9b", "Return JSON.", num_ctx=32768)
    assert captured["body"]["options"]["num_ctx"] == 32768
    assert captured["body"]["options"]["num_predict"] == 4096
    with pytest.raises(OllamaGenerationError):
        service.generate("qwen3.5:9b", "Return JSON.", num_ctx=0)


def test_generate_requires_installed_model(monkeypatch) -> None:
    service = OllamaService()
    monkeypatch.setattr(service, "available_models", lambda: ["qwen2.5:7b"])

    with pytest.raises(OllamaModelMissingError):
        service.generate("missing-model", "question")


def test_available_model_check(monkeypatch) -> None:
    service = OllamaService()
    monkeypatch.setattr(service, "available_models", lambda: ["qwen3.5:9b"])

    with pytest.raises(OllamaModelMissingError, match="gemma4:12b"):
        service.generate("gemma4:12b", "question")


def test_choose_default_model_handles_empty() -> None:
    assert choose_default_model([]) is None


def test_build_evidence_context_preserves_pdf_page() -> None:
    records = [(1, "Document synthetic.pdf — Page 1", "A synthetic witness stated that the light was red.")]
    context = build_evidence_context([("doc-1", "synthetic.pdf", records)])

    assert "DOCUMENT: synthetic.pdf" in context
    assert "LOCATION: PAGE 1" in context
    assert "CITATION KEY: DOC:doc-1|PAGE:1" in context
    assert "EXACT TEXT:" in context
    assert "Document synthetic.pdf — Page 1" in context


def test_build_evidence_context_marks_docx_without_page() -> None:
    records = [(None, "Document synthetic.docx — DOCX (no reliable page mapping)", "Paragraph one")]
    context = build_evidence_context([("doc-2", "synthetic.docx", records)])

    assert "NO RELIABLE PAGE MAPPING" in context
    assert "synthetic.docx" in context
    assert "CITATION KEY: DOC:doc-2|PAGE:NONE" in context


def test_build_evidence_context_limit() -> None:
    records = [(1, "Document synthetic.pdf — Page 1", "A" * (MAX_EVIDENCE_CHARS + 100))]
    context = build_evidence_context([("doc-1", "synthetic.pdf", records)])

    assert len(context) <= MAX_EVIDENCE_CHARS


def test_evidence_prompt_requires_insufficient_evidence_acknowledgment() -> None:
    prompt = build_evidence_prompt("What is proved?", "[PAGE A-1] A synthetic statement.")

    assert "only the supplied evidence" in prompt.lower()
    assert "insufficient" in prompt.lower()
    assert "invent" in prompt.lower()
    assert "verified facts" in prompt.lower()
    assert "legal opinions" in prompt.lower()
    assert "litigation strategy" in prompt.lower()
