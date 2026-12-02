# Veritaxon Master Development Plan

## Phases
0. Environment Assessment and Project Setup — complete
1. Application Foundation — complete
2. Document Management and Processing — complete for synthetic-data MVP scope
3. Local AI Integration — preparation complete; implementation pending approval
4. Evidence Intelligence
5. Reporting and Export
6. Security and Data Protection
7. Testing and MVP Validation

No phase advances without testing, documentation, and product owner approval.

## Phase 0 Closure

- Project directory, Git repository, documentation, Python virtual environment, and macOS environment are established.
- Ollama 0.40.16 and both local evaluation models are available.
- Qwen 3.5 9B is the provisional MVP model for initial application development.
- Gemma 4 12B remains available as an alternative.
- Original synthetic benchmark and independent audit are preserved outside the application repository.
- The second focused benchmark was started but was stopped successfully before completion; partial work remains outside the repository.
- No application code, application dependency changes, Git commits, or GitHub repository creation occurred in Phase 0.

## Phase 1 — Application Foundation

Phase 1 established the Streamlit entry point, local navigation, SQLite foundation, case management, configuration, logging, automated tests, and localhost-only binding.

## Phase 2 — Document Management and Processing

### Synthetic-data MVP scope complete
- Streamlit supports PDF, DOCX, and TXT upload into existing cases.
- Original files are stored locally outside public directories.
- Internal UUID filenames prevent uploaded names from becoming storage paths.
- SQLite stores document metadata and a case foreign-key relationship.
- Duplicate detection, size/type validation, reconciliation, and physical cleanup are implemented for local synthetic testing.
- Independent reviews identified remaining security and consistency risks, which are documented rather than hidden.

### Explicit exclusions
- OCR and text extraction
- Full document search
- AI document analysis
- Ollama document integration
- Cloud services
- Real client documents

## Phase 3 — Local AI Integration Preparation

### Approved preparation scope
- Verify the existing Ollama process and local API configuration.
- Keep Qwen 3.5 9B as the provisional initial local model.
- Keep Gemma 4 12B as an alternative without switching defaults during implementation.
- Design a local-only Ollama service adapter.
- Define request, response, timeout, cancellation, and error-handling interfaces.
- Add configuration for local model name and host; do not enable cloud mode.
- Use synthetic text fixtures only; do not use uploaded real documents.
- Record model prompts and responses outside confidential application storage.
- Add tests using mocked Ollama responses before live local smoke tests.
- Treat model output as untrusted and prepare evidence/citation boundaries for later phases.

### Phase 3 implementation is not approved by this preparation update
Implementation may begin only after the product owner explicitly approves the Phase 3 implementation scope and the outstanding Phase 2 targeted remediation is accepted.
