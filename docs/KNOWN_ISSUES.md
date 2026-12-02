# Known Issues

## Resolved in Phase 2A Remediation
- Upload staging and startup reconciliation
- Physical-file cleanup service for case deletion
- Stronger PDF and DOCX structural validation
- Symlink rejection and strict storage-root containment
- Explicit SQLite schema-version checks and migration from version 1
- Owner-only data, document, pending, and log permissions
- Reduced absolute-path and sensitive-filename UI exposure
- Remediation tests for crashes, database failures, symlinks, corrupt files, migrations, and duplicates

## Remaining Risks
- Authentication and encryption are not implemented
- Malware scanning is not implemented
- Files are not encrypted at rest
- A crash during physical cleanup can leave an unreferenced file until reconciliation
- Browser-level upload testing remains outstanding
- DOCX and PDF parsing is validation-oriented and not a security scanner

## Verified Constraints

- Development on Apple M3 Pro, 18 GB RAM, macOS Tahoe 26.6.2
- Verified live MacBook storage: 116 GB available on November 20, 2026
- Raspberry Pi 5 target: user-reported 8 GB RAM, 512 GB NVMe, approximately 400 GB available; unverified
- ARM64 architecture on the development Mac
- Python 3.11.5
- Git 2.51.0
- Ollama 0.40.16
- Initial commit `ff40fae` exists on `main`
- Qwen 3.5 9B is the provisional MVP model
- Gemma 4 12B remains the alternative model

## Implemented Phase 1 and Phase 2A Protections

- Streamlit is configured to bind to `127.0.0.1` only
- Usage-stat collection is disabled in the application configuration
- SQLite values use parameterized queries
- Confidential `data/` contents are excluded by Git rules
- Local `logs/` output is excluded by Git rules
- Environment-secret files are excluded by Git rules
- PDF, DOCX, and TXT validation is implemented
- Per-file upload size is configurable
- Internal document filenames use UUIDs
- Duplicate documents are detected by SHA-256 within a case
- Document metadata has a foreign key to the cases table
- Database schema metadata records schema version 2

## Outstanding Assessments and Limitations

- Authentication is not implemented
- Encryption at rest and in transit for application data is not implemented
- Network binding is implemented, but access-control protections remain absent
- Uploaded-file content integrity and malware scanning are not implemented
- DOCX validation checks the ZIP signature but does not fully validate package structure
- TXT validation requires UTF-8 text
- OCR and text extraction are not implemented
- Document search and AI processing are not implemented
- Database file and log permissions rely on operating-system defaults
- Streamlit UI upload behavior needs browser-level tests
- Raspberry Pi 5 deployment constraints, operating system, Linux architecture, and software environment
- Storage capacity requirements for application data and local models
- GitHub private-repository decision remains pending

## Phase 2 Synthetic-MVP Closure

Phase 2 is complete for synthetic-data MVP development. It does not establish production readiness, malware safety, encrypted storage, authentication, or real-document reliability.

Before Phase 3 implementation begins, the final targeted Phase 2A remediation suite and documentation should be reviewed independently.

## Phase 4 Part 1 Limitations

- Scanned PDFs require OCR and are not processed in this phase
- DOCX documents do not have reliable page mapping
- PDF text from image-only pages may be empty
- Table reading in DOCX is limited to displayed cell text and row order
- Extracted text is not yet used in the Ollama prompt
- Embeddings and semantic search are not implemented

## Phase 4 Part 2 Limitations

- Extracted text selection is local and not semantically ranked.
- Large evidence sets are truncated to the configured context limit.
- OCR remains unavailable.
- Manual context is clearly marked synthetic/testing only.
