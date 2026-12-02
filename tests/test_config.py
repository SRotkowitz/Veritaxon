from pathlib import Path

from app.config import Settings, ensure_local_directories


def test_settings_load_with_environment(monkeypatch, tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    log_dir = tmp_path / "logs"
    documents_dir = data_dir / "documents"
    monkeypatch.setenv("VERITAXON_DATA_DIR", str(data_dir))
    monkeypatch.setenv("VERITAXON_LOG_DIR", str(log_dir))
    monkeypatch.setenv("VERITAXON_DOCUMENTS_DIR", str(documents_dir))
    monkeypatch.setenv("VERITAXON_DATABASE", str(data_dir / "custom.db"))
    monkeypatch.setenv("VERITAXON_MAX_UPLOAD_MB", "10")
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:11434")

    settings = Settings.load()

    assert settings.data_dir == data_dir.resolve()
    assert settings.log_dir == log_dir.resolve()
    assert settings.documents_dir == documents_dir.resolve()
    assert settings.max_upload_bytes == 10 * 1024 * 1024
    assert settings.database_path == (data_dir / "custom.db").resolve()
    assert settings.ollama_host == "http://127.0.0.1:11434"


def test_ensure_local_directories(tmp_path: Path) -> None:
    settings = Settings(
        project_root=tmp_path,
        data_dir=tmp_path / "data",
        database_path=tmp_path / "data" / "test.db",
        log_dir=tmp_path / "logs",
        documents_dir=tmp_path / "data" / "documents",
        max_upload_bytes=25 * 1024 * 1024,
        ollama_host="http://127.0.0.1:11434",
    )

    ensure_local_directories(settings)

    assert settings.data_dir.is_dir()
    assert settings.log_dir.is_dir()
    assert settings.documents_dir.is_dir()
