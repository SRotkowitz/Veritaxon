# Architecture

## Verified Development Environment
- macOS: Tahoe 26.6.2
- MacBook: Apple M3 Pro, 18 GB unified memory
- Verified MacBook available storage: 116 GB on November 20, 2026
- Architecture: ARM64
- Python: 3.11.5
- Standalone Python: `/Library/Frameworks/Python.framework/Versions/3.11/bin/python3`
- Project environment: `.venv` in the project root
- Conda is not used for the project environment
- Ollama: 0.40.16, local service only
- Streamlit: bound to `127.0.0.1` by checked-in local configuration

## Local Model Position
- Qwen 3.5 9B is the provisional initial model for MVP development.
- Gemma 4 12B remains available as an alternative.
- Neither selection is final production approval.
- Model choice will be re-evaluated during application testing.

## Security Status
- Localhost binding is implemented for the Phase 1 application.
- Authentication is not implemented.
- Encryption at rest and in transit is not implemented beyond operating-system and transport defaults.
- Confidential case data remains outside Git and should not be used during development.

## Phase 2A Document Storage
- Uploaded PDFs, DOCX files, and TXT files are stored below `data/documents/` by default.
- Internal storage names use UUIDs; original filenames are retained only as display metadata.
- SQLite records document metadata and foreign-key relationships to cases.
- Uploaded content is excluded from Git through the existing `data/*` ignore rule.
- Duplicate documents are detected by SHA-256 within the same case.
- OCR, text extraction, search, and AI processing are not implemented in Phase 2A.

## Phase 2A Remediated Document Storage
- Uploads are staged in a private `.pending` directory with owner-only permissions.
- Metadata is inserted before final placement, then the staged file is atomically moved.
- Startup reconciliation removes metadata whose file is missing and removes orphaned staged/unreferenced files.
- Case deletion removes document metadata by foreign-key cascade and attempts physical file cleanup.
- PDF validation requires PDF signatures, objects, catalog metadata, and EOF/xref markers.
- DOCX validation requires a valid ZIP package, content metadata, and `word/document.xml`.
- Storage roots and case directories reject symbolic links and must remain below the configured root.
- Internal filenames use UUIDs and do not use user-provided paths.
- OCR, text extraction, search, AI, and cloud services remain unimplemented.

## Proposed Raspberry Pi 5 Deployment Target
- Proposed target: Raspberry Pi 5
- User-reported memory: 8 GB RAM
- User-reported storage: 512 GB NVMe SSD
- User-reported available storage: approximately 400 GB
- Operating system: Not yet verified
- Linux architecture: Not yet verified
- Software environment: Not yet verified

## Initial Proposed Stack
- Python
- Streamlit
- SQLite
- PyMuPDF
- python-docx
- Ollama, subject to hardware evaluation

## Platform Strategy
- macOS: Primary development machine
- Linux: Portable deployment target
- Raspberry Pi 5: Future deployment target
- Android: Future mobile client

Final architecture remains subject to validation.
