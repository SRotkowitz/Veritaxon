# Project Status

Current phase: Phase 4 — Local AI Integration complete for the approved synthetic interface scope

## Phase 4 Part 1

- TXT text extraction implemented
- PDF text extraction implemented page by page with PyMuPDF
- DOCX paragraph and table extraction implemented with python-docx
- DOCX page numbers are explicitly unavailable
- Extracted text and status are stored with document/case relationships
- Extraction is integrated into the document upload workflow

## Phase 4 Part 2

- Existing extracted documents can be selected by case in Local AI Findings.
- Failed or empty extraction statuses are excluded from document selection.
- Evidence context preserves document filenames, IDs, PDF pages, and DOCX no-page labels.
- The 12,000-character evidence context limit is enforced.
- Manual synthetic context remains available as an optional test supplement.
- AI findings are displayed separately from selected source material.

## Phase 3 Completed
- Local Ollama adapter implemented at `127.0.0.1:11434`
- Qwen 3.5 9B is the default model
- Gemma 4 12B is available as an alternative
- Streamlit AI interface supports model selection, synthetic context, question entry, prompt preview, and response display
- Evidence-grounded system instructions are included
- Ollama unavailable, missing-model, timeout, and generation-error handling is implemented
- One live synthetic Qwen 3.5 9B interaction completed successfully
- No OCR, extraction, search, embeddings, cloud AI, or contradiction detection was added

## Verified Hardware
- Computer: Apple MacBook Pro
- Processor: Apple M3 Pro
- Unified memory: 18 GB
- macOS: Tahoe 26.6.2
- Verified MacBook available storage on November 20, 2026: 116 GB
- Raspberry Pi 5 memory: 8 GB (user-reported; not independently verified)
- Raspberry Pi 5 storage: 512 GB NVMe (user-reported; not independently verified)
- Raspberry Pi 5 available storage: approximately 400 GB (user-reported; not independently verified)
- Development architecture: ARM64
- Raspberry Pi OS and Linux architecture remain unverified

## Verified Software
- Python: 3.11.5
- Git: 2.51.0
- Standalone Python path: `/Library/Frameworks/Python.framework/Versions/3.11/bin/python3`
- Project virtual environment: `.venv`
- Ollama: 0.40.16
- Streamlit: 1.67.0 or later in project `.venv`
- pytest: 8.4.2 or later in project `.venv`
- SQLite: Python standard-library implementation
- Conda: 23.7.4 (not used for this project environment)

## Local Models
- Qwen 3.5 9B: available locally; provisionally selected for initial MVP development
- Gemma 4 12B: available locally; retained as an alternative
- Ollama Cloud, external AI APIs, and model uploads are not enabled

## Completed
- Veritaxon directory created
- Initial folder structure created
- Git repository initialized on `main`
- Initial Git commit `ff40fae` created and remains HEAD
- Git ignore rules created
- Hardware and software environment verified
- Standalone Python 3.11.5 selected
- Isolated `.venv` created and verified
- Ollama installed and verified locally
- Qwen 3.5 9B and Gemma 4 12B made available for evaluation
- Original synthetic legal benchmark and independent audit completed outside the repository
- Phase 1 Streamlit and SQLite foundation completed
- Phase 1 case create, open/select, update, and navigation functionality completed
- Phase 2A PDF, DOCX, and TXT upload storage implemented
- Phase 2A document metadata and SQLite foreign-key relationship implemented
- Duplicate, invalid-file, missing-case, and storage-error handling implemented
- Automated Phase 1 and Phase 2A tests pass
- Phase 1 application foundation remains operational
- Phase 2A upload and storage implementation is complete
- Staged crash-recovery upload handling is implemented
- Startup reconciliation removes missing metadata and orphan/staged files
- Case deletion removes stored document files and cascades metadata
- PDF and DOCX package validation is strengthened
- Storage symlinks and path escape attempts are rejected
- SQLite migration metadata and unsupported-version checks are implemented
- File and log permissions are restricted to owner-only where supported
- UI settings no longer expose absolute storage paths
- Automated remediation tests have been added
- Phase 3 preparation complete; implementation awaiting approval
