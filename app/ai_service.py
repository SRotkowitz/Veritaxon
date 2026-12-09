from __future__ import annotations

import json
import socket
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass


ALLOWED_LOCAL_HOSTS = (
    "http://127.0.0.1:11434",
    "http://localhost:11434",
)
DEFAULT_OLLAMA_HOST = "http://localhost:11434"
PREFERRED_MODEL_PREFIXES = (
    "qwen2.5:",
    "qwen2.5",
    "qwen2:",
    "qwen3.5:",
    "qwen3:",
    "qwen",
)
DEFAULT_MODEL_FALLBACK = "qwen2.5"
MAX_EVIDENCE_CHARS = 12000
# Stop a runaway generation. A normal analysis pass is well under this.
MAX_GENERATION_TOKENS = 4096

# Backward-compatible aliases used by older tests/UI references.
ALLOWED_MODELS = PREFERRED_MODEL_PREFIXES
DEFAULT_MODEL = DEFAULT_MODEL_FALLBACK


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


class OllamaCancelledError(OllamaError):
    pass


@dataclass(frozen=True)
class OllamaResult:
    model: str
    response: str
    total_duration_ns: int | None = None
    eval_count: int | None = None
    eval_duration_ns: int | None = None
    prompt_eval_count: int | None = None
    prompt_eval_duration_ns: int | None = None


@dataclass(frozen=True)
class OllamaConnectionStatus:
    connected: bool
    host: str
    version: str
    models: tuple[str, ...]
    message: str


def normalize_ollama_host(host: str) -> str:
    cleaned = (host or "").strip().rstrip("/")
    if cleaned in {"http://127.0.0.1:11434", "http://localhost:11434"}:
        return cleaned
    raise OllamaError("Only the local Ollama service at localhost:11434 or 127.0.0.1:11434 is allowed")


def choose_default_model(available_models: list[str]) -> str | None:
    if not available_models:
        return None

    lowered = [(model, model.casefold()) for model in available_models]
    for prefix in PREFERRED_MODEL_PREFIXES:
        prefix_cf = prefix.casefold()
        for original, model_cf in lowered:
            if model_cf == prefix_cf or model_cf.startswith(prefix_cf):
                return original
    return available_models[0]


class OllamaService:
    def __init__(self, host: str = DEFAULT_OLLAMA_HOST, timeout_seconds: int = 600) -> None:
        self.host = normalize_ollama_host(host)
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
            names = [str(model["name"]) for model in payload.get("models", []) if model.get("name")]
            return sorted(set(names), key=str.casefold)
        except urllib.error.URLError as exc:
            raise OllamaUnavailableError("Ollama is unavailable. Start the local Ollama app and retry.") from exc
        except TimeoutError as exc:
            raise OllamaTimeoutError("Timed out while listing local Ollama models.") from exc
        except json.JSONDecodeError as exc:
            raise OllamaUnavailableError("Ollama returned an invalid model list.") from exc

    def connection_status(self) -> OllamaConnectionStatus:
        try:
            version_payload = self.health()
            models = tuple(self.available_models())
            version = str(version_payload.get("version") or "unknown")
            return OllamaConnectionStatus(
                connected=True,
                host=self.host,
                version=version,
                models=models,
                message=f"Connected to local Ollama {version} at {self.host}",
            )
        except OllamaError as exc:
            return OllamaConnectionStatus(
                connected=False,
                host=self.host,
                version="",
                models=tuple(),
                message=str(exc),
            )

    def generate(
        self,
        model: str,
        prompt: str,
        temperature: float = 0.0,
        cancel_check: Callable[[], bool] | None = None,
        progress_callback: Callable[[str], None] | None = None,
        num_ctx: int | None = None,
    ) -> OllamaResult:
        if not model.strip():
            raise OllamaModelMissingError("Select a local Ollama model.")
        if not prompt.strip():
            raise OllamaGenerationError("A prompt is required.")

        available = self.available_models()
        if model not in available:
            raise OllamaModelMissingError(
                f"The local model '{model}' is not installed in Ollama. Available: {', '.join(available) or 'none'}."
            )

        payload = {
            "model": model,
            "prompt": prompt,
            "stream": True,
            # Disable model "thinking" channels so structured JSON lands in response.
            "think": False,
            "options": {
                "temperature": temperature,
                "seed": 0,
                "num_predict": MAX_GENERATION_TOKENS,
            },
        }
        if num_ctx is not None:
            if num_ctx < 1:
                raise OllamaGenerationError("A context length must be a positive number of tokens.")
            payload["options"]["num_ctx"] = num_ctx
        chunks: list[str] = []
        thinking_chunks: list[str] = []
        total_duration_ns = None
        eval_count = None
        eval_duration_ns = None
        prompt_eval_count = None
        prompt_eval_duration_ns = None
        # urlopen's timeout is per socket operation, not a total generation budget.
        # Slow continuous streams can therefore run forever unless we enforce a deadline.
        timeout_seconds = max(1.0, float(self.timeout_seconds))
        deadline = time.monotonic() + timeout_seconds

        def _raise_if_timed_out() -> None:
            if time.monotonic() >= deadline:
                raise OllamaTimeoutError("The local model did not finish before the timeout.")

        def _apply_remaining_socket_timeout(response: object) -> None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise OllamaTimeoutError("The local model did not finish before the timeout.")
            try:
                sock = response.fp.raw._sock  # type: ignore[attr-defined]
                sock.settimeout(remaining)
            except Exception:
                # Best-effort; wall-clock checks still bound total runtime between reads.
                pass

        try:
            request = urllib.request.Request(
                f"{self.host}/api/generate",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
                while True:
                    _raise_if_timed_out()
                    if cancel_check and cancel_check():
                        raise OllamaCancelledError("Generation cancelled.")
                    _apply_remaining_socket_timeout(response)
                    line = response.readline()
                    _raise_if_timed_out()
                    if not line:
                        break
                    try:
                        event = json.loads(line.decode("utf-8"))
                    except json.JSONDecodeError as exc:
                        raise OllamaGenerationError("Ollama returned an invalid generation stream.") from exc

                    piece = str(event.get("response") or "")
                    if piece:
                        chunks.append(piece)
                        if progress_callback:
                            progress_callback("".join(chunks))
                    thinking_piece = str(event.get("thinking") or "")
                    if thinking_piece:
                        thinking_chunks.append(thinking_piece)

                    if event.get("done"):
                        total_duration_ns = event.get("total_duration")
                        eval_count = event.get("eval_count")
                        eval_duration_ns = event.get("eval_duration")
                        prompt_eval_count = event.get("prompt_eval_count")
                        prompt_eval_duration_ns = event.get("prompt_eval_duration")
                        break
        except OllamaCancelledError:
            raise
        except OllamaTimeoutError:
            raise
        except TimeoutError as exc:
            raise OllamaTimeoutError("The local model did not finish before the timeout.") from exc
        except socket.timeout as exc:
            raise OllamaTimeoutError("The local model did not finish before the timeout.") from exc
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", None)
            if isinstance(reason, (TimeoutError, socket.timeout)):
                raise OllamaTimeoutError("The local model did not finish before the timeout.") from exc
            raise OllamaUnavailableError("The local Ollama service became unavailable.") from exc

        text = "".join(chunks).strip()
        if not text and thinking_chunks:
            # Some local builds still emit only thinking content; do not treat it as validated output.
            raise OllamaGenerationError(
                "The local model returned thinking content without a usable response. "
                "Retry with a model that supports non-thinking JSON output."
            )
        if not text:
            raise OllamaGenerationError("The local model returned no response.")

        return OllamaResult(
            model=model,
            response=text,
            total_duration_ns=total_duration_ns,
            eval_count=eval_count,
            eval_duration_ns=eval_duration_ns,
            prompt_eval_count=prompt_eval_count,
            prompt_eval_duration_ns=prompt_eval_duration_ns,
        )


def build_evidence_prompt(question: str, synthetic_context: str) -> str:
    from app.citations import build_citation_prompt

    clean_question = question.strip()
    clean_context = synthetic_context.strip()
    if not clean_question:
        raise OllamaGenerationError("A question is required.")

    if len(clean_context) > MAX_EVIDENCE_CHARS:
        clean_context = clean_context[:MAX_EVIDENCE_CHARS]
        last_period = clean_context.rfind(".")
        if last_period != -1:
            clean_context = clean_context[: last_period + 1]

    try:
        return build_citation_prompt(clean_question, clean_context)
    except ValueError as exc:
        raise OllamaGenerationError(str(exc)) from exc


def build_evidence_context(document_records: list[tuple[str, str, list]]) -> str:
    from app.citations import build_evidence_units, format_evidence_context

    normalized = []
    for item in document_records:
        if len(item) >= 5:
            document_id, filename, text_records, storage_location, file_type = item[:5]
        else:
            document_id, filename, text_records = item[:3]
            storage_location, file_type = "", ""
        normalized.append((document_id, filename, text_records, storage_location, file_type))

    units = build_evidence_units(normalized)
    return format_evidence_context(units, max_chars=MAX_EVIDENCE_CHARS)
