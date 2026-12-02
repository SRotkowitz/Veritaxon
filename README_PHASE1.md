# Veritaxon Phase 1 and Phase 2A Foundation

## Local Setup

Activate the existing project environment:

```sh
source .venv/bin/activate
pip install -r requirements.txt
```

Run the Streamlit application:

```sh
streamlit run app/main.py
```

The checked-in `.streamlit/config.toml` binds the server to `127.0.0.1` only and disables usage-stat collection.

Run automated tests:

```sh
pytest -q
```

## Data Location

The default SQLite database is `data/veritaxon.db`. It is excluded from Git by the existing `data/*` ignore rule.

The database layer provides case create, read, list, and update operations. The Streamlit UI can create, select/open, display, and update cases.

Phase 2A provides local PDF, DOCX, and TXT upload and storage only. Uploaded files are stored beneath `data/documents/` using UUID-based filenames for privacy. The original filenames are used as metadata for display purposes only. Uploaded files are staged and reconciled after the application startup, with protections against path traversal and symlink escape attacks.

Optional environment variables:

- `VERITAXON_DATA_DIR`
- `VERITAXON_DATABASE`
- `VERITAXON_LOG_DIR`
- `VERITAXON_DOCUMENTS_DIR`
- `VERITAXON_MAX_UPLOAD_MB` (default: 25)
- `OLLAMA_HOST`

## Security Status

The application is restricted to localhost in the checked-in Streamlit configuration. Authentication and encryption are not implemented and remain outstanding security requirements.

No real client documents or confidential case data should be used during development. OCR, text extraction, search, AI processing, and cloud services are not implemented.
