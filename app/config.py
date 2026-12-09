from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    project_root: Path
    data_dir: Path
    database_path: Path
    log_dir: Path
    documents_dir: Path
    max_upload_bytes: int
    ollama_host: str

    @classmethod
    def load(cls) -> "Settings":
        project_root = Path(__file__).resolve().parent.parent
        data_dir = Path(os.getenv("VERITAXON_DATA_DIR", project_root / "data")).expanduser().resolve()
        log_dir = Path(os.getenv("VERITAXON_LOG_DIR", project_root / "logs")).expanduser().resolve()
        documents_dir = Path(os.getenv("VERITAXON_DOCUMENTS_DIR", data_dir / "documents")).expanduser().resolve()
        database_path = Path(os.getenv("VERITAXON_DATABASE", data_dir / "veritaxon.db")).expanduser().resolve()
        try:
            max_upload_bytes = int(os.getenv("VERITAXON_MAX_UPLOAD_MB", "25")) * 1024 * 1024
        except ValueError:
            max_upload_bytes = 25 * 1024 * 1024
        if max_upload_bytes <= 0:
            max_upload_bytes = 25 * 1024 * 1024
        return cls(
            project_root=project_root,
            data_dir=data_dir,
            database_path=database_path,
            log_dir=log_dir,
            documents_dir=documents_dir,
            max_upload_bytes=max_upload_bytes,
            ollama_host=(
                os.getenv("OLLAMA_HOST", "http://localhost:11434").strip()
                or "http://localhost:11434"
            ),
        )


def ensure_local_directories(settings: Settings) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.log_dir.mkdir(parents=True, exist_ok=True)
    settings.documents_dir.mkdir(parents=True, exist_ok=True)

    for directory in (settings.data_dir, settings.log_dir, settings.documents_dir):
        if directory.is_symlink():
            raise RuntimeError("A configured local directory is a symbolic link")
        directory.chmod(0o700)
