from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass


ALLOWED_MODELS = ("qwen3.5:9b", "gemma4:12b")
DEFAULT_MODEL = "qwen3.5:9b"
MAX_EVIDENCE_CHARS = 12000


class OllamaError(Exception):
    pass


class OllamaUnavailableError(OllamaError):
    pass


class OllamaModelMissingError(OllamaError):
    pass


class OllamaTimeoutError(OllamaError):
    pass


class OllamaGenerationError(OllamaError):
    pass


@dataclass(frozen=True)
class OllamaResult:
    model: str
    response: str
    total_duration_ns: int | None = None
    eval_count: int | None = None
    eval_duration_ns: int | None = None


class OllamaService:
    def __init__(self, host: str = "http://127.0.0.1:11434", timeout_seconds: int = 600) -> None:
        if host != "http://127.0.0.1:11434":
            raise OllamaError("Only the local Ollama service at 127.0.0.1:11434 is allowed")
        self.host = host.rstrip("/")
        self.timeout_seconds = timeout_seconds

    def health(self) -> dict:
        try:
            request = urllib.request.Request(f"{self.host}/api/version", method="GET")
            with urllib.request.urlopen(request, timeout=5) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.URLError as exc:
            raise OllamaUnavailableError("Ollama is unavailable. Start the local Ollama app and retry.") from exc
        except TimeoutError as exc:
            raise OllamaTimeoutError("Timed out while checking the local Ollama service.") from exc
        except json.JSONDecodeError as exc:
            raise OllamaUnavailableError("Ollama returned an invalid version response.") from exc

    def available_models(self) -> list[str]:
        try:
            request = urllib.request.Request(f"{self.host}/api/tags", method="GET")
            with urllib.request.urlopen(request, timeout=5) as response:
                payload = json.loads(response.read().decode("utf-8"))
            return [str(model["name"]) for model in payload.get("models", []) if model.get("name")]
        except urllib.error.URLError as exc:
            raise OllamaUnavailableError("Ollama is unavailable. Start the local Ollama app and retry.") from exc
        except TimeoutError as exc:
            raise OllamaTimeoutError("Timed out while listing local Ollama models.") from exc
        except json.JSONDecodeError as exc:
            raise OllamaUnavailableError("Ollama returned an invalid model list.") from exc

    def generate(self, model: str, prompt: str, temperature: float = 0.0) -> OllamaResult:
        if model not in ALLOWED_MODELS:
            raise OllamaModelMissingError("The selected model is not one of the approved local models.")
        if not prompt.strip():
            raise OllamaGenerationError("A prompt is required.")

        available = self.available_models()
        if model not in available:
            raise OllamaModelMissingError(f"The local model '{model}' is not available.")

        payload = {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "options": {"temperature": temperature, "seed": 0},
        }
        try:
            request = urllib.request.Request(
                f"{self.host}/api/generate",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                result = json.loads(response.read().decode("utf-8"))
        except TimeoutError as exc:
            raise OllamaTimeoutError("The local model did not finish before the timeout.") from exc
        except urllib.error.URLError as exc:
            raise OllamaUnavailableError("The local Ollama service became unavailable.") from exc
        except json.JSONDecodeError as exc:
            raise OllamaGenerationError("Ollama returned an invalid generation response.") from exc

        text = str(result.get("response", "")).strip()
        if not text:
            raise OllamaGenerationError("The local model returned no response.")

        return OllamaResult(
            model=model,
            response=text,
            total_duration_ns=result.get("total_duration"),
            eval_count=result.get("eval_count"),
            eval_duration_ns=result.get("eval_duration"),
        )


def build_evidence_prompt(question: str, synthetic_context: str) -> str:
    clean_question = question.strip()
    clean_context = synthetic_context.strip()
    if not clean_question:
        raise OllamaGenerationError("A question is required.")

    if len(clean_context) > MAX_EVIDENCE_CHARS:
        clean_context = clean_context[:MAX_EVIDENCE_CHARS]
        # Find the last period within the limit to avoid cutting off mid-sentence
        last_period = clean_context.rfind(".")
        if last_period != -1:
            clean_context = clean_context[:last_period + 1]

    return (
        "Use only the supplied evidence below. Do not use outside information.\n"
        "Never invent facts, quotations, citations, page references, or source names.\n"
        "Do not decide which witness is truthful or assign legal liability.\n"
        "If evidence is insufficient, explicitly state that the answer cannot be determined.\n"
        "Distinguish documented facts, witness statements, allegations, inferences, and unverified information.\n"
        "Cite exact source labels and page labels from the supplied context only.\n"
        "If no relevant evidence exists, say that it is not established.\n\n"
        f"SYNTHETIC CONTEXT:\n{clean_context or '[No synthetic context supplied]'}\n\n"
        f"QUESTION:\n{clean_question}\n\n"
        "ANSWER FORMAT:\n"
        "1. Answer the question.\n"
        "2. List evidence and exact source/page labels.\n"
        "3. List unsupported or insufficient areas.\n"
        "4. Separate facts, witness statements, allegations, inferences, and unverified information.\n"
    )


def build_evidence_context(document_records: list[tuple[str, str, list]]) -> str:
    sections = []
    remaining = MAX_EVIDENCE_CHARS

    for document_id, filename, text_records in document_records:
        if remaining <= 0:
            break

        section_lines = [f"DOCUMENT: {filename}", f"DOCUMENT ID: {document_id}"]
        for record in text_records:
            if remaining <= 0:
                break

            if hasattr(record, "page_number"):
                page_number = record.page_number
                source_label = record.source_label
                text = record.text_content
                requires_ocr = bool(getattr(record, "requires_ocr", False))
            else:
                page_number = record[0] if isinstance(record, tuple) else None
                source_label = record[1] if isinstance(record, tuple) else "Source"
                text = record[2] if isinstance(record, tuple) else str(record)
                requires_ocr = bool(record[3]) if isinstance(record, tuple) and len(record) > 3 else False

            if requires_ocr or not str(text).strip():
                continue

            if page_number is None:
                location = "NO RELIABLE PAGE MAPPING"
            else:
                location = f"PAGE {page_number}"

            block = f"SOURCE: {source_label}\nLOCATION: {location}\n{text.strip()}"
            if len(block) > remaining:
                block = block[:remaining]
            section_lines.append(block)
            remaining -= len(block)

        sections.append("\n\n".join(section_lines))

    if not sections:
        return "[No extracted document evidence supplied]"

    context = "\n\n====================\n\n".join(sections)
    truncation_marker = "\n\n[Evidence context truncated to the configured 12,000-character limit]"
    if remaining <= 0:
        available = max(0, MAX_EVIDENCE_CHARS - len(truncation_marker))
        return context[:available] + truncation_marker
    return context
