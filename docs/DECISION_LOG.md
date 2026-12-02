# Decision Log

## Initial Decisions

1. Develop locally on Apple M3 Pro.
2. Use Python as the primary programming language.
3. Maintain Linux compatibility.
4. Keep confidential case data outside Git.
5. Use a private GitHub repository if approved.
6. Defer Android deployment until the core application works.
7. Do not use external AI services without approval.

## Phase 0 Environment Decisions

1. The development Mac is an M3 Pro with 18 GB RAM, macOS Tahoe 26.6.2, and ARM64 architecture.
2. Python 3.11.5 and Git 2.51.0 are verified development tools.
3. The standalone Python executable `/Library/Frameworks/Python.framework/Versions/3.11/bin/python3` is used for the project environment.
4. The project uses an isolated `.venv` environment in the repository root; Conda is not used.
5. Initial Git commit `ff40fae` exists on the `main` branch.
6. GitHub repository creation remains pending product-owner/technical-lead approval.
7. Ollama 0.40.16 was installed from the official macOS source and operates locally without cloud sign-in or external AI API use.

## Phase 0 Model Evaluation Decisions

1. Qwen 3.5 9B and Gemma 4 12B were both made available locally for synthetic evaluation.
2. The original synthetic benchmark and independent audit scored Qwen 4.40/5 and Gemma 4.10/5 using the documented audit methodology.
3. Qwen 3.5 9B is provisionally selected as the initial model for MVP development.
4. Gemma 4 12B remains available as an alternative.
5. Neither model is finally approved for production; both require application-level testing and repeated evaluation.
6. The smaller follow-up benchmark was not completed and was stopped successfully.

## Phase 1 Remediation Decisions

1. Streamlit is configured to bind only to `127.0.0.1`.
2. The Streamlit UI now supports selecting/opening and updating existing cases.
3. User-provided case names are rendered with normal text controls rather than interpolated Markdown.
4. Database tests now cover repeated initialization, update validation, missing updates, reopen persistence, and custom parent directories.
5. Authentication and encryption are intentionally not implemented in this phase and remain documented future security requirements.

## Phase 2 Synthetic-MVP Closure

1. Phase 2 is complete only for synthetic-data MVP development.
2. Document upload/storage does not imply production readiness or real-document support.
3. OCR, text extraction, search, AI processing, and Ollama document integration remain excluded.
4. Phase 3 implementation requires separate approval after final Phase 2A remediation review.

## Phase 3 Local AI Decisions

1. Ollama requests are restricted to `127.0.0.1:11434`.
2. Qwen 3.5 9B is the provisional default model.
3. Gemma 4 12B is available only as an alternative local model.
4. AI prompts require synthetic context and evidence-grounding restrictions.
5. No real documents or cloud AI services are used in this phase.
