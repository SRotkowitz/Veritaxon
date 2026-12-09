"""Per-case grounded chat history for Veritaxon."""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path


@dataclass
class ChatMessage:
    role: str  # "user" | "assistant"
    content: str
    message_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    citations: list[dict] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    model: str = ""


def chat_dir(data_dir: Path) -> Path:
    path = Path(data_dir) / "chats"
    path.mkdir(parents=True, exist_ok=True)
    return path


def chat_path(data_dir: Path, case_id: int) -> Path:
    return chat_dir(data_dir) / f"case_{case_id}.json"


def empty_thread() -> list[ChatMessage]:
    return []


def load_chat(data_dir: Path, case_id: int | None) -> list[ChatMessage]:
    if case_id is None:
        return empty_thread()
    path = chat_path(data_dir, case_id)
    if not path.is_file():
        return empty_thread()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return empty_thread()
    messages: list[ChatMessage] = []
    for item in payload.get("messages", []):
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "").strip()
        content = str(item.get("content") or "").strip()
        if role not in {"user", "assistant"} or not content:
            continue
        messages.append(
            ChatMessage(
                role=role,
                content=content,
                message_id=str(item.get("message_id") or uuid.uuid4()),
                created_at=str(item.get("created_at") or ""),
                citations=list(item.get("citations") or []),
                issues=list(item.get("issues") or []),
                model=str(item.get("model") or ""),
            )
        )
    return messages


def save_chat(data_dir: Path, case_id: int, messages: list[ChatMessage]) -> None:
    path = chat_path(data_dir, case_id)
    payload = {
        "case_id": case_id,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "messages": [asdict(message) for message in messages],
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass


def clear_chat(data_dir: Path, case_id: int) -> None:
    path = chat_path(data_dir, case_id)
    if path.is_file():
        path.unlink()


def append_exchange(
    messages: list[ChatMessage],
    *,
    question: str,
    answer: str,
    model: str = "",
    citations: list[dict] | None = None,
    issues: list[str] | None = None,
) -> list[ChatMessage]:
    updated = list(messages)
    updated.append(ChatMessage(role="user", content=question.strip()))
    updated.append(
        ChatMessage(
            role="assistant",
            content=answer.strip() or "No answer was returned.",
            model=model,
            citations=list(citations or []),
            issues=list(issues or []),
        )
    )
    return updated
