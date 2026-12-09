from __future__ import annotations

import html
import subprocess
from pathlib import Path

import streamlit as st

from app.config import Settings, ensure_local_directories
from app.database import Database
from app.documents import (
    DocumentService,
    DuplicateDocumentError,
    InvalidDocumentError,
    DocumentStorageError,
    safe_display_filename,
)
from app.logging_config import configure_logging
from app.case_chat import (
    append_exchange,
    clear_chat,
    load_chat,
    save_chat,
)
from app.ui_theme import (
    apply_veritaxon_theme,
    file_extension_label,
    finding_badge_class,
    format_bytes,
    format_date,
    render_app_header,
    render_empty_desk,
    render_page_intro,
)


st.set_page_config(
    page_title="Veritaxon",
    page_icon="⚖",
    layout="wide",
    initial_sidebar_state="collapsed",
)

settings = Settings.load()
ensure_local_directories(settings)
logger = configure_logging(settings.log_dir)
database = Database(settings.database_path)
database.initialize()
document_service = DocumentService(database, settings.documents_dir, settings.max_upload_bytes)
try:
    document_service.reconcile()
except DocumentStorageError:
    logger.exception("Document storage reconciliation failed")
    st.error("Document storage could not be verified. Check the application log.")

from app.ai_service import (
    OllamaCancelledError,
    OllamaError,
    OllamaService,
    OllamaTimeoutError,
    build_evidence_prompt,
    choose_default_model,
)
from app.analysis import (
    ANALYSIS_FUNCTIONS,
    build_analysis_prompt,
    validate_analysis_response,
)
from app.citations import (
    build_evidence_units,
    citation_link_label,
    evidence_batches,
    format_evidence_context,
    pdf_page_count,
    render_pdf_page_image,
    verify_analysis,
)
from app.extraction import DocumentExtractor, ExtractionError
from app.organize import REVIEW_SECTIONS, apply_rank_marks, rank_section
from app.workspace import (
    WORKSPACE_SECTION_ORDER,
    WORKSPACE_SECTION_TITLES,
    clear_case_workspace,
    empty_workspace,
    filter_workspace_findings,
    format_findings_context,
    load_case_workspace,
    merge_analysis_result,
    save_case_workspace,
    source_viewer_payload,
    workspace_section_summary,
)

ollama = OllamaService(settings.ollama_host)
connection = ollama.connection_status()
installed_models = list(connection.models)
if installed_models:
    default_model = choose_default_model(installed_models) or installed_models[0]
    default_index = installed_models.index(default_model)
else:
    default_model = ""
    default_index = 0

try:
    cases = database.list_cases()
except Exception:
    logger.exception("Failed to list cases")
    st.error("Cases could not be loaded.")
    cases = []

if "selected_case_id" not in st.session_state:
    st.session_state["selected_case_id"] = cases[0].id if cases else None
if "viewer_document_id" not in st.session_state:
    st.session_state["viewer_document_id"] = None
if "viewer_page" not in st.session_state:
    st.session_state["viewer_page"] = 1
if "viewer_zoom" not in st.session_state:
    st.session_state["viewer_zoom"] = 1.5
if "active_tab" not in st.session_state:
    st.session_state["active_tab"] = "Analysis"

if st.session_state["selected_case_id"] is not None:
    if not any(case.id == st.session_state["selected_case_id"] for case in cases):
        st.session_state["selected_case_id"] = cases[0].id if cases else None

selected_case = next(
    (case for case in cases if case.id == st.session_state["selected_case_id"]),
    None,
)

case_documents = []
if selected_case is not None:
    try:
        case_documents = document_service.list_documents(selected_case.id)
    except Exception:
        logger.exception("Failed to list documents")
        st.error("Documents could not be loaded.")
        case_documents = []

workspace = st.session_state.get("case_workspace")
if selected_case is not None:
    if workspace is None or workspace.case_id != selected_case.id:
        try:
            workspace = load_case_workspace(
                database, selected_case.id, selected_case.name
            )
        except Exception:
            logger.exception(
                "Failed to load persisted workspace for case id=%s",
                selected_case.id,
            )
            workspace = empty_workspace(selected_case.id, selected_case.name)
        st.session_state["case_workspace"] = workspace
else:
    workspace = empty_workspace()

matter_name = selected_case.name if selected_case is not None else "Untitled case"


def _activate_case(case_id: int | None) -> None:
    """Switch the active case and clear case-scoped UI state."""
    previous_id = st.session_state.get("selected_case_id")
    st.session_state["selected_case_id"] = case_id
    # Applied to the nav dropdown on the next run, before that widget mounts.
    st.session_state["_pending_global_case_id"] = case_id
    st.session_state["viewer_document_id"] = None
    st.session_state.pop("source_viewer", None)
    st.session_state.pop("case_workspace", None)
    st.session_state.pop("vtx_question_result", None)
    st.session_state.pop("confirm_remove_pending", None)
    # Drop shared uploader/doc picker state so prior-case files never linger.
    st.session_state.pop("case_uploader", None)
    st.session_state.pop("ingest_doc_select", None)
    if previous_id is not None:
        st.session_state.pop(f"case_uploader_{previous_id}", None)
        st.session_state.pop(f"ingest_doc_select_{previous_id}", None)
        # Force a fresh empty uploader widget for the previous case key too.
        epoch_key = f"case_uploader_epoch_{previous_id}"
        st.session_state[epoch_key] = int(st.session_state.get(epoch_key, 0)) + 1
    if case_id is not None:
        epoch_key = f"case_uploader_epoch_{case_id}"
        st.session_state[epoch_key] = int(st.session_state.get(epoch_key, 0)) + 1
        st.session_state.pop(f"case_uploader_{case_id}", None)
        st.session_state.pop(f"ingest_doc_select_{case_id}", None)


def _case_option_labels(case_rows: list) -> dict[int, str]:
    """Build unique dropdown labels keyed by case id."""
    labels: dict[int, str] = {}
    seen: dict[str, int] = {}
    for case in case_rows:
        base = case.name.strip() or f"Case #{case.id}"
        if base in seen:
            labels[case.id] = f"{base} · #{case.id}"
        else:
            labels[case.id] = base
            seen[base] = case.id
    return labels


apply_veritaxon_theme()
render_app_header(matter_name)

# Primary places — Cases / Analysis / Evidence / Chat (Grok-like: clear surfaces)
TAB_ORDER = ("Cases", "Analysis", "Evidence", "Chat")
if st.session_state.get("active_tab") == "Ingest":
    st.session_state["active_tab"] = "Cases"
if "active_tab" not in st.session_state or st.session_state["active_tab"] not in TAB_ORDER:
    st.session_state["active_tab"] = "Analysis"

nav_cols = st.columns([1, 1, 1, 1, 2.6, 0.85])
for index, tab_name in enumerate(TAB_ORDER):
    with nav_cols[index]:
        if index == 0:
            st.markdown(
                '<div class="vtx-nav-flag" style="height:0;overflow:hidden"></div>',
                unsafe_allow_html=True,
            )
        is_active = st.session_state["active_tab"] == tab_name
        if st.button(
            tab_name,
            key=f"nav_tab_{tab_name}",
            use_container_width=True,
            type="primary" if is_active else "secondary",
        ):
            st.session_state["active_tab"] = tab_name
            st.rerun()

# Persistent case switcher — available on every tab.
with nav_cols[4]:
    st.markdown(
        '<div class="vtx-case-switch-flag" style="height:0;overflow:hidden"></div>',
        unsafe_allow_html=True,
    )
    if cases:
        case_labels = _case_option_labels(cases)
        case_ids = [case.id for case in cases]
        selected_id = st.session_state.get("selected_case_id")
        if selected_id not in case_ids:
            _activate_case(case_ids[0])
            st.rerun()

        # Create/delete set _pending_global_case_id then rerun. Apply it here
        # before the selectbox mounts — never overwrite a user dropdown change.
        pending_id = st.session_state.pop("_pending_global_case_id", None)
        if pending_id is not None and pending_id in case_ids:
            st.session_state["global_case_select_id"] = pending_id
        elif st.session_state.get("global_case_select_id") not in case_ids:
            st.session_state["global_case_select_id"] = selected_id

        chosen_id = st.selectbox(
            "Active case",
            case_ids,
            format_func=lambda case_id: case_labels.get(case_id, f"Case #{case_id}"),
            key="global_case_select_id",
            label_visibility="collapsed",
            help="Switch cases from any screen. Vault, analysis, evidence, and chat follow this case.",
        )
        if chosen_id != st.session_state.get("selected_case_id"):
            st.session_state["show_new_case"] = False
            _activate_case(chosen_id)
            st.rerun()
    else:
        st.session_state.pop("_pending_global_case_id", None)
        st.session_state.pop("global_case_select_id", None)
        st.caption("No cases yet")

with nav_cols[5]:
    if st.button(
        "New case",
        key="nav_new_case",
        use_container_width=True,
        help="Create a new case",
    ):
        st.session_state["show_new_case"] = True
        st.session_state["active_tab"] = "Cases"
        st.rerun()

active_tab = st.session_state["active_tab"]
# Keep local references aligned with the global switcher after possible switch.
selected_case = next(
    (case for case in cases if case.id == st.session_state["selected_case_id"]),
    None,
)
matter_name = selected_case.name if selected_case is not None else "Untitled case"


def _open_in_evidence(document) -> None:
    st.session_state["viewer_document_id"] = document.id
    st.session_state["viewer_page"] = 1
    st.session_state["source_viewer"] = {
        "document_id": document.id,
        "document_name": document.original_filename,
        "page_number": 1 if document.file_type == "pdf" else None,
        "matched_passage": "",
        "storage_location": document.storage_location,
        "file_type": document.file_type,
        "page_text": "",
        "citation_label": document.original_filename,
    }
    st.session_state["active_tab"] = "Evidence"


def _build_evidence_units_for_case() -> list:
    units = []
    if selected_case is None:
        return units
    analyzable = [
        document
        for document in case_documents
        if document.extraction_status in {"extracted", "partial"}
    ]
    document_records = []
    for document in analyzable:
        text_records = [
            record
            for record in database.list_extracted_text(document.id)
            if record.text_content.strip() and not record.requires_ocr
        ]
        if not text_records:
            continue
        document_records.append(
            (
                document.id,
                document.original_filename,
                text_records,
                document.storage_location,
                document.file_type,
            )
        )
    return build_evidence_units(document_records)


# ---------------------------------------------------------------------------
# CASES (ingest)
# ---------------------------------------------------------------------------
if active_tab == "Cases":
    doc_count = len(case_documents) if selected_case is not None else 0
    render_page_intro(
        "Workspace",
        "Cases &amp; documents",
        "Select a case and import the files you want Veritaxon to analyze.",
        aside=f"{len(cases)} case(s) · {doc_count} file(s)",
    )

    if "show_new_case" not in st.session_state:
        st.session_state["show_new_case"] = not cases

    ingest_left, ingest_right = st.columns([0.95, 2.2], gap="large")

    with ingest_left:
        st.markdown(
            '<div class="vtx-rail" style="height:0;overflow:hidden"></div>'
            '<p class="vtx-section-label">Case</p>'
            '<p class="vtx-hint">Switch cases anytime from the menu in the top bar. '
            "Each case keeps its own vault, findings, and chat on this machine.</p>",
            unsafe_allow_html=True,
        )

        if not st.session_state.get("show_new_case"):
            if st.button(
                "New case",
                type="primary",
                use_container_width=True,
                key="open_new_case",
            ):
                st.session_state["show_new_case"] = True
                st.rerun()

        if st.session_state.get("show_new_case"):
            st.markdown(
                '<p class="vtx-section-label">Create case</p>',
                unsafe_allow_html=True,
            )
            # Epoch remounts empty fields without mutating widget state after render.
            create_epoch = int(st.session_state.get("new_case_form_epoch", 0))
            new_name = st.text_input(
                "Case name",
                placeholder="e.g. Smith leave file",
                key=f"new_case_name_{create_epoch}",
            )
            new_description = st.text_area(
                "Notes",
                height=70,
                placeholder="Optional working notes",
                key=f"new_case_notes_{create_epoch}",
            )
            if st.button(
                "Create case",
                type="primary",
                use_container_width=True,
                key="create_case_btn",
            ):
                try:
                    created = database.create_case(new_name, new_description)
                    vault_path = document_service.ensure_case_vault(created.id)
                    _activate_case(created.id)
                    st.session_state["show_new_case"] = False
                    st.session_state["new_case_form_epoch"] = create_epoch + 1
                    st.session_state["case_created_notice"] = (
                        f"Created “{created.name}” with vault {vault_path.name}."
                    )
                    logger.info(
                        "Created case id=%s vault=%s", created.id, vault_path
                    )
                    st.rerun()
                except ValueError as exc:
                    st.error(str(exc))
                except DocumentStorageError as exc:
                    st.error(f"Case was created but its document vault failed: {exc}")
                except Exception:
                    logger.exception("Failed to create case")
                    st.error("The case could not be created.")
            if st.button("Cancel", use_container_width=True, key="cancel_new_case_btn"):
                st.session_state["show_new_case"] = False
                st.session_state["new_case_form_epoch"] = create_epoch + 1
                st.rerun()

        notice = st.session_state.pop("case_created_notice", None)
        if notice:
            st.success(notice)

        # Refresh case list after possible create in this run
        try:
            cases = database.list_cases()
        except Exception:
            logger.exception("Failed to refresh cases")
            cases = []

        selected_case = next(
            (
                case
                for case in cases
                if case.id == st.session_state.get("selected_case_id")
            ),
            None,
        )

        if st.session_state.get("show_new_case"):
            st.caption("Use the top-bar case menu anytime to switch after you finish.")
        elif not cases or selected_case is None:
            st.caption("No cases yet. Create one to begin.")
        else:
            st.markdown(
                f'<p class="vtx-active-case-name">{html.escape(selected_case.name)}</p>',
                unsafe_allow_html=True,
            )
            try:
                vault_path = document_service.ensure_case_vault(selected_case.id)
                st.caption(
                    f"Updated {format_date(selected_case.updated_at)} · "
                    f"Vault: {vault_path.name}"
                )
            except Exception:
                logger.exception(
                    "Failed to ensure vault for case id=%s", selected_case.id
                )
                st.caption(f"Last updated {format_date(selected_case.updated_at)}")

            with st.expander("Edit case details", expanded=False):
                updated_name = st.text_input(
                    "Name",
                    value=selected_case.name,
                    key=f"edit_case_name_{selected_case.id}",
                )
                updated_description = st.text_area(
                    "Notes",
                    value=selected_case.description,
                    height=70,
                    key=f"edit_case_notes_{selected_case.id}",
                )
                if st.button("Save case details", key=f"save_case_{selected_case.id}"):
                    try:
                        database.update_case(
                            selected_case.id, updated_name, updated_description
                        )
                        st.success("Case details saved.")
                        st.rerun()
                    except ValueError as exc:
                        st.error(str(exc))
                    except Exception:
                        logger.exception("Failed to update case")
                        st.error("The case could not be updated.")

            with st.expander("Delete case", expanded=False):
                st.caption(
                    "Deletes this case, its document vault, findings, and chat history."
                )
                delete_ok = st.checkbox(
                    "I understand this permanently deletes the case and its vault",
                    key=f"confirm_delete_case_{selected_case.id}",
                )
                if st.button(
                    "Delete case permanently",
                    disabled=not delete_ok,
                    key=f"delete_case_{selected_case.id}",
                    use_container_width=True,
                ):
                    try:
                        clear_chat(settings.data_dir, selected_case.id)
                        result = document_service.delete_case(selected_case.id)
                        if result.success:
                            remaining = [
                                case
                                for case in database.list_cases()
                                if case.id != selected_case.id
                            ]
                            _activate_case(remaining[0].id if remaining else None)
                            st.rerun()
                        else:
                            st.error("Case deletion cleanup was incomplete.")
                    except Exception:
                        logger.exception("Failed to delete case")
                        st.error("The case could not be deleted.")
    with ingest_right:
        st.markdown(
            '<p class="vtx-section-label">Documents</p>'
            '<p class="vtx-hint">Import PDF, DOCX, or TXT. Files remain on this machine.</p>',
            unsafe_allow_html=True,
        )
        if selected_case is None:
            st.caption("Select or create a case first, then import files here.")
        else:
            # Case-scoped key + epoch so uploads from another case never reappear.
            uploader_epoch = int(
                st.session_state.get(f"case_uploader_epoch_{selected_case.id}", 0)
            )
            uploads = st.file_uploader(
                "Add files",
                type=["pdf", "docx", "txt"],
                accept_multiple_files=True,
                help="Stored only in this case’s local vault.",
                key=f"case_uploader_{selected_case.id}_{uploader_epoch}",
            )
            if uploads:
                stored_names: list[str] = []
                for uploaded in uploads:
                    try:
                        document = document_service.upload(
                            selected_case.id,
                            uploaded.name,
                            uploaded.getvalue(),
                        )
                        try:
                            DocumentExtractor(database).extract_and_store(document.id)
                            stored_names.append(document.original_filename)
                            st.success(f"Stored in this case: {document.original_filename}")
                        except ExtractionError as exc:
                            stored_names.append(document.original_filename)
                            st.warning(
                                f"Stored: {document.original_filename}. Extraction: {exc}"
                            )
                    except InvalidDocumentError as exc:
                        st.error(f"{safe_display_filename(uploaded.name)}: {exc}")
                    except DuplicateDocumentError as exc:
                        st.warning(f"{safe_display_filename(uploaded.name)}: {exc}")
                    except Exception:
                        logger.exception("Document upload failed")
                        st.error(
                            f"{safe_display_filename(uploaded.name)}: could not be stored."
                        )
                # Reset uploader so queued files clear after processing.
                st.session_state[f"case_uploader_epoch_{selected_case.id}"] = (
                    uploader_epoch + 1
                )
                st.rerun()

            try:
                case_documents = document_service.list_documents(selected_case.id)
            except Exception:
                logger.exception("Failed to list documents")
                case_documents = []

            st.caption(
                f"{len(case_documents)} file(s) in vault case-{selected_case.id}"
            )

            if not case_documents:
                st.markdown(
                    '<div class="vtx-card placeholder"><h3>No documents yet</h3>'
                    "<p>This case’s vault is empty. Drop files above to add evidence.</p></div>",
                    unsafe_allow_html=True,
                )
            else:
                doc_by_name = {}
                for document in case_documents:
                    label = document.original_filename
                    if label in doc_by_name:
                        label = f"{document.original_filename} · {document.id[:8]}"
                    doc_by_name[label] = document

                st.markdown(
                    '<p class="vtx-section-label">Selected file</p>',
                    unsafe_allow_html=True,
                )
                selected_doc_label = st.selectbox(
                    "Choose a document",
                    list(doc_by_name),
                    key=f"ingest_doc_select_{selected_case.id}",
                    label_visibility="collapsed",
                )
                document = doc_by_name[selected_doc_label]
                status_label = {
                    "extracted": "Ready for analysis",
                    "partial": "Partially extracted",
                    "pending": "Extraction pending",
                    "failed": "Extraction failed",
                }.get(document.extraction_status, document.extraction_status)
                st.caption(
                    f"{format_bytes(document.file_size)} · "
                    f"{format_date(document.uploaded_at)} · {status_label}"
                )
                view_col, remove_col = st.columns(2)
                with view_col:
                    if st.button(
                        "Open in Evidence",
                        type="primary",
                        use_container_width=True,
                        key="ingest_open_evidence",
                    ):
                        _open_in_evidence(document)
                        st.rerun()
                with remove_col:
                    if st.button(
                        "Remove file",
                        use_container_width=True,
                        key="ingest_remove_selected",
                    ):
                        st.session_state["confirm_remove_pending"] = document.id

                if st.session_state.get("confirm_remove_pending") == document.id:
                    st.warning("Delete this local file from the case?")
                    c1, c2 = st.columns(2)
                    with c1:
                        if st.button("Keep file", key="cancel_rm_selected"):
                            st.session_state.pop("confirm_remove_pending", None)
                            st.rerun()
                    with c2:
                        if st.button(
                            "Delete file",
                            type="primary",
                            key="confirm_rm_selected",
                        ):
                            try:
                                document_service.delete_document(str(document.id))
                                if st.session_state.get("viewer_document_id") == document.id:
                                    st.session_state.pop("source_viewer", None)
                                    st.session_state["viewer_document_id"] = None
                                st.session_state.pop("confirm_remove_pending", None)
                                st.rerun()
                            except Exception:
                                logger.exception(
                                    "Failed to delete document id=%s", document.id
                                )
                                st.error("The document could not be removed.")

                st.markdown(
                    f'<p class="vtx-heading">All files ({len(case_documents)})</p>',
                    unsafe_allow_html=True,
                )
                for document in case_documents:
                    ext = file_extension_label(document.original_filename)
                    st.markdown(
                        f"""
                        <div class="vtx-doc">
                          <span class="vtx-doc-icon">{html.escape(ext)}</span>
                          <span>
                            <div class="vtx-doc-name">{html.escape(document.original_filename)}</div>
                            <div class="vtx-meta">{html.escape(format_bytes(document.file_size))} · {html.escape(format_date(document.uploaded_at))}</div>
                          </span>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )


# ---------------------------------------------------------------------------
# ANALYSIS — controls (left) + findings (right)
# ---------------------------------------------------------------------------
elif active_tab == "Analysis":
    summary_preview = workspace_section_summary(workspace)
    render_page_intro(
        "Analysis",
        "Findings workspace",
        "Run structured analysis in the left rail. Review findings on the right. Use Chat for freeform questions.",
        aside=f"{summary_preview['facts'] + summary_preview['timeline'] + summary_preview['contradictions'] + summary_preview['gaps']} finding(s)",
    )

    desk_empty = selected_case is None or (
        not case_documents and workspace.total_findings() == 0
    )

    if desk_empty and selected_case is None:
        render_empty_desk(
            "No case selected",
            "Open Cases, create a case, and import documents before running analysis.",
        )
        if st.button("Go to Cases", type="primary", key="analysis_goto_cases_empty"):
            st.session_state["active_tab"] = "Cases"
            st.rerun()
    elif desk_empty and not case_documents and workspace.total_findings() == 0:
        render_empty_desk(
            "No documents to analyze",
            "This case has no imported files yet. Add PDFs or text files under Cases, then return here.",
        )
        if st.button("Go to Cases", type="primary", key="analysis_goto_cases_docs"):
            st.session_state["active_tab"] = "Cases"
            st.rerun()
    else:
        summary = workspace_section_summary(workspace)
        controls_col, results_col = st.columns([0.9, 2.4], gap="large")

        # —— LEFT: analysis configuration ——
        with controls_col:
            st.markdown(
                '<div class="vtx-rail" style="height:0;overflow:hidden"></div>'
                '<p class="vtx-section-label">Setup</p>'
                '<p class="vtx-hint">Choose model, documents, and analysis type.</p>',
                unsafe_allow_html=True,
            )
            if connection.connected:
                st.markdown(
                    f'<p class="vtx-status ok">{html.escape(connection.message)}</p>',
                    unsafe_allow_html=True,
                )
            else:
                st.markdown(
                    f'<p class="vtx-status err">{html.escape(connection.message)}</p>',
                    unsafe_allow_html=True,
                )

            st.markdown(
                '<p class="vtx-section-label">1 · Local model</p>',
                unsafe_allow_html=True,
            )
            if installed_models:
                model = st.selectbox(
                    "Local model",
                    installed_models,
                    index=default_index,
                    key="vtx_model_select",
                    label_visibility="collapsed",
                )
            else:
                model = ""
                st.warning("No local Ollama models are installed. Install a model, then refresh.")

            st.markdown(
                '<p class="vtx-section-label">2 · Documents</p>',
                unsafe_allow_html=True,
            )
            analyzable = [
                document
                for document in case_documents
                if document.extraction_status in {"extracted", "partial"}
            ]
            evidence_units = []
            if analyzable:
                document_options = {}
                for document in analyzable:
                    label = document.original_filename
                    if label in document_options:
                        label = f"{document.original_filename} · {document.id[:8]}"
                    document_options[label] = document
                default_labels = list(document_options)[: min(3, len(document_options))]
                selected_labels = st.multiselect(
                    "Evidence documents",
                    list(document_options),
                    default=default_labels,
                    key=f"vtx_documents_{selected_case.id if selected_case else 'none'}",
                    label_visibility="collapsed",
                    help="Only extracted text from this case is sent to the local model.",
                )
                document_records = []
                for label in selected_labels:
                    document = document_options[label]
                    text_records = [
                        record
                        for record in database.list_extracted_text(document.id)
                        if record.text_content.strip() and not record.requires_ocr
                    ]
                    if not text_records:
                        continue
                    document_records.append(
                        (
                            document.id,
                            document.original_filename,
                            text_records,
                            document.storage_location,
                            document.file_type,
                        )
                    )
                evidence_units = build_evidence_units(document_records)
                st.markdown(
                    f'<p class="vtx-hint">{len(document_records)} document(s) ready</p>',
                    unsafe_allow_html=True,
                )
            else:
                st.markdown(
                    '<p class="vtx-hint">Import and extract documents under Cases first.</p>',
                    unsafe_allow_html=True,
                )

            evidence_context = format_evidence_context(evidence_units)
            # Batch analysis actions only — freeform Q&A lives in Chat
            function_labels = {
                "workspace": "Full analysis (recommended)",
            }
            for function_id, meta in ANALYSIS_FUNCTIONS.items():
                function_labels[function_id] = meta["label"]
            st.markdown(
                '<p class="vtx-section-label">3 · Analysis type</p>',
                unsafe_allow_html=True,
            )
            selected_function_label = st.selectbox(
                "What to run",
                list(function_labels.values()),
                key="veritaxon_function",
                label_visibility="collapsed",
            )
            selected_function_id = next(
                function_id
                for function_id, label in function_labels.items()
                if label == selected_function_label
            )
            if selected_function_id in ANALYSIS_FUNCTIONS:
                st.markdown(
                    f'<p class="vtx-hint">{html.escape(ANALYSIS_FUNCTIONS[selected_function_id]["description"])}</p>',
                    unsafe_allow_html=True,
                )
            elif selected_function_id == "workspace":
                st.markdown(
                    '<p class="vtx-hint">Runs facts, timeline, contradictions, and gaps in one pass.</p>',
                    unsafe_allow_html=True,
                )
            st.markdown(
                '<p class="vtx-hint">For freeform questions about this case, use the Chat tab.</p>',
                unsafe_allow_html=True,
            )

            question = ""

            st.markdown(
                '<p class="vtx-section-label">4 · Run</p>',
                unsafe_allow_html=True,
            )
            run_clicked = st.button(
                "Run analysis",
                type="primary",
                use_container_width=True,
                disabled=not connection.connected or not model or not evidence_units,
                key="analysis_run",
            )
            cancel_col, clear_col = st.columns(2)
            with cancel_col:
                if st.button("Cancel", use_container_width=True, key="analysis_cancel"):
                    st.session_state["vtx_cancel"] = True
                    st.warning("Cancel requested.")
            with clear_col:
                clear_clicked = st.button(
                    "Clear findings",
                    use_container_width=True,
                    disabled=selected_case is None,
                    key="analysis_clear",
                )

            with st.expander("Advanced settings", expanded=False):
                st.text_input(
                    "Local Ollama host", value=settings.ollama_host, disabled=True
                )
                st.caption("Bound to 127.0.0.1 only. No cloud AI services.")
                st.caption(
                    f"Max upload: {settings.max_upload_bytes // (1024 * 1024)} MB"
                )

            if clear_clicked and selected_case is not None:
                try:
                    clear_case_workspace(database, selected_case.id)
                except Exception:
                    logger.exception(
                        "Failed to clear workspace for case id=%s", selected_case.id
                    )
                    st.error("Workspace could not be cleared from storage.")
                else:
                    st.session_state["case_workspace"] = empty_workspace(
                        selected_case.id, selected_case.name
                    )
                    st.session_state.pop("vtx_question_result", None)
                    st.rerun()

            if run_clicked and selected_case is not None:
                st.session_state["vtx_cancel"] = False
                run_workspace = st.session_state.get("case_workspace")
                if run_workspace is None or run_workspace.case_id != selected_case.id:
                    try:
                        run_workspace = load_case_workspace(
                            database, selected_case.id, selected_case.name
                        )
                    except Exception:
                        logger.exception(
                            "Failed to load workspace for case id=%s before analysis",
                            selected_case.id,
                        )
                        run_workspace = empty_workspace(
                            selected_case.id, selected_case.name
                        )

                try:
                    if selected_function_id != "question":
                        run_workspace.issues.clear()
                    batches = evidence_batches(evidence_units) or [evidence_units]
                    part_count = max(1, len(batches))
                    jobs: list[tuple] = []
                    if selected_function_id == "question":
                        jobs.append(("question", None, 0))
                    elif selected_function_id == "workspace":
                        for function_id in ("identify", "timeline", "gaps"):
                            for part_index, batch in enumerate(batches, start=1):
                                jobs.append((function_id, batch, part_index))
                        jobs.append(("compare", None, 0))
                    else:
                        for part_index, batch in enumerate(batches, start=1):
                            jobs.append((selected_function_id, batch, part_index))
                    with st.status(
                        "Running local Veritaxon analysis…", expanded=True
                    ) as status:
                        status.write(f"Connected to {connection.host}")
                        status.write(f"Model: {model}")
                        if part_count > 1 and selected_function_id != "question":
                            status.write(f"Reading the documents in {part_count} parts.")

                        def progress(partial_text: str) -> None:
                            status.write(
                                f"Received {len(partial_text)} characters from local model…"
                            )

                        replaced_sections: set[str] = set()
                        for job_function, job_batch, part_index in jobs:
                            if st.session_state.get("vtx_cancel"):
                                raise OllamaCancelledError("Generation cancelled.")
                            function_id = (
                                "contradictions" if job_function == "compare" else job_function
                            )
                            label = function_labels.get(function_id, function_id)
                            if job_function == "compare" and part_count > 1:
                                status.write(f"Running: {label} · across all parts")
                            elif part_count > 1 and job_function != "question":
                                status.write(
                                    f"Running: {label} · part {part_index} of {part_count}"
                                )
                            else:
                                status.write(f"Running: {label}")
                            try:
                                if function_id == "question":
                                    prompt = build_evidence_prompt(
                                        question, evidence_context
                                    )
                                elif job_function == "compare":
                                    prompt = build_analysis_prompt(
                                        "contradictions",
                                        format_findings_context(run_workspace),
                                    )
                                else:
                                    evidence = format_evidence_context(job_batch)
                                    if part_count > 1:
                                        evidence = (
                                            f"This is part {part_index} of {part_count} "
                                            "of the case documents. Use only this part.\n\n"
                                            + evidence
                                        )
                                    prompt = build_analysis_prompt(function_id, evidence)
                                result = ollama.generate(
                                    model,
                                    prompt,
                                    temperature=0.0,
                                    cancel_check=lambda: bool(
                                        st.session_state.get("vtx_cancel")
                                    ),
                                    progress_callback=progress,
                                )
                                status.write(
                                    "Validating response against local evidence…"
                                )
                                if function_id == "question":
                                    analysis = verify_analysis(
                                        result.response, evidence_units
                                    )
                                    st.session_state["vtx_question_result"] = (
                                        analysis
                                    )
                                else:
                                    analysis_result = validate_analysis_response(
                                        function_id,
                                        result.response,
                                        evidence_units,
                                    )
                                    if analysis_result.parse_status == "structured":
                                        run_workspace = merge_analysis_result(
                                            run_workspace,
                                            analysis_result,
                                            replace_target_sections=function_id
                                            not in replaced_sections,
                                        )
                                        replaced_sections.add(function_id)
                                    else:
                                        run_workspace.issues.append(
                                            f"{analysis_result.function_label} failed validation."
                                        )
                                st.session_state["vtx_model"] = result.model
                                st.session_state["vtx_stats"] = (
                                    result.eval_count,
                                    result.eval_duration_ns,
                                )
                            except OllamaCancelledError:
                                raise
                            except OllamaTimeoutError as exc:
                                label = function_labels.get(function_id, function_id)
                                status.write(f"Timed out: {label}")
                                if function_id == "question":
                                    st.warning(str(exc))
                                else:
                                    run_workspace.issues.append(
                                        f"{label} timed out and was skipped."
                                    )
                                continue
                            except OllamaError as exc:
                                label = function_labels.get(function_id, function_id)
                                status.write(f"Failed: {label}")
                                if function_id == "question":
                                    st.error(str(exc))
                                else:
                                    run_workspace.issues.append(
                                        f"{label} failed: {exc}"
                                    )
                                continue

                        rank_labels = {
                            "facts": "Rank key facts",
                            "timeline": "Rank timeline",
                            "gaps": "Rank gaps",
                        }
                        if selected_function_id == "workspace":
                            rank_targets = list(REVIEW_SECTIONS)
                        elif selected_function_id in {"identify", "organize"}:
                            rank_targets = ["facts"]
                        elif selected_function_id in rank_labels:
                            rank_targets = [selected_function_id]
                        else:
                            rank_targets = []
                        for section_id in rank_targets:
                            section_findings = run_workspace.section_items(section_id)
                            if not section_findings:
                                continue
                            label = rank_labels[section_id]
                            status.write(f"Running: {label}")
                            try:
                                marks = rank_section(
                                    section_findings,
                                    lambda prompt: ollama.generate(
                                        model, prompt, temperature=0.0
                                    ).response,
                                    section_id,
                                )
                                run_workspace = apply_rank_marks(
                                    run_workspace, section_id, marks
                                )
                            except OllamaError:
                                run_workspace.issues.append(
                                    f"{label} could not be finished."
                                )
                            except Exception:
                                logger.exception("Ranking failed for %s", section_id)
                                run_workspace.issues.append(
                                    f"{label} could not be finished."
                                )

                        if part_count > 1 and selected_function_id != "question":
                            note = (
                                f"The documents were read in {part_count} parts "
                                "so text after the first portion was included."
                            )
                            if note not in run_workspace.unsupported_items:
                                run_workspace.unsupported_items.append(note)
                        st.session_state["case_workspace"] = run_workspace
                        workspace = run_workspace
                        try:
                            save_case_workspace(database, run_workspace)
                        except Exception:
                            logger.exception(
                                "Failed to persist workspace for case id=%s",
                                selected_case.id,
                            )
                            st.warning(
                                "Workspace updated in session, but could not be saved."
                            )
                        status.update(label="Workspace updated", state="complete")
                except OllamaCancelledError as exc:
                    st.warning(str(exc))
                except OllamaError as exc:
                    st.error(str(exc))
                except Exception:
                    logger.exception("Veritaxon analysis failed")
                    st.error("Veritaxon analysis failed. Check the application log.")

        # —— RIGHT: overview + findings ——
        with results_col:
            st.markdown(
                f"""
                <div class="vtx-summary">
                  <span class="vtx-chip"><strong>{html.escape(selected_case.name if selected_case else "Untitled")}</strong></span>
                  <span class="vtx-chip"><strong>{len(case_documents)}</strong> docs</span>
                  <span class="vtx-chip"><strong>{summary['facts']}</strong> facts</span>
                  <span class="vtx-chip"><strong>{summary['timeline']}</strong> timeline</span>
                  <span class="vtx-chip"><strong>{summary['contradictions']}</strong> contradictions</span>
                  <span class="vtx-chip"><strong>{summary['gaps']}</strong> gaps</span>
                </div>
                """,
                unsafe_allow_html=True,
            )

            filter_query = st.text_input(
                "Search findings",
                key="workspace_filter",
                placeholder="Filter by text, source, or topic…",
            )
            for issue in workspace.issues:
                st.warning(issue)

            total_findings = workspace.total_findings()
            if total_findings == 0:
                st.markdown(
                    """
                    <div class="vtx-card placeholder">
                      <h3>No findings yet</h3>
                      <p>Use the Setup panel on the left. Choose Full analysis (recommended),
                      then click Run analysis.</p>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

            evidence_units_for_links = evidence_units or _build_evidence_units_for_case()

            for section_id in WORKSPACE_SECTION_ORDER:
                title = WORKSPACE_SECTION_TITLES[section_id]
                findings = filter_workspace_findings(
                    workspace.section_items(section_id), filter_query
                )
                if not findings:
                    continue
                st.markdown(
                    f'<p class="vtx-heading">{html.escape(title)} · {len(findings)}</p>',
                    unsafe_allow_html=True,
                )
                max_visible = st.session_state.get(
                    f"workspace_visible_{section_id}", 25
                )
                for finding in findings[:max_visible]:
                    badge = finding_badge_class(
                        finding.is_documented_fact,
                        finding.presentation_label,
                        finding.epistemic_status,
                    )
                    excerpts_html = ""
                    for excerpt in finding.evidence_excerpts:
                        excerpts_html += (
                            f'<div class="vtx-excerpt">{html.escape(excerpt)}</div>'
                        )
                    if not excerpts_html and finding.is_documented_fact is False:
                        excerpts_html = (
                            '<div class="vtx-meta">'
                            "No verified source excerpt for this item.</div>"
                        )
                    meta_bits = [finding.origin_label]
                    if finding.subcategory:
                        meta_bits.append(finding.subcategory)
                    meta_line = " · ".join(bit for bit in meta_bits if bit)
                    st.markdown(
                        f"""
                        <div class="vtx-card vtx-finding {badge}">
                          <span class="vtx-badge {badge}">{html.escape(finding.presentation_label)}</span>
                          <h3>{html.escape(finding.ai_description)}</h3>
                          <div class="vtx-meta">{html.escape(meta_line)}</div>
                          {excerpts_html}
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )
                    if finding.citations:
                        for citation_index, citation in enumerate(finding.citations):
                            cite_label = citation_link_label(citation)
                            verify_label = citation.verification_status.replace("_", " ")
                            st.caption(f"Source: {cite_label} · {verify_label}")
                            if st.button(
                                f"Open source · {cite_label}",
                                key=(
                                    f"ws_open_{section_id}_{finding.finding_id}"
                                    f"_{citation_index}"
                                ),
                            ):
                                payload = source_viewer_payload(
                                    citation, evidence_units_for_links
                                )
                                if not payload.get("storage_location"):
                                    try:
                                        document = database.get_document(
                                            citation.document_id
                                        )
                                        payload["storage_location"] = (
                                            document.storage_location
                                        )
                                        payload["file_type"] = document.file_type
                                    except Exception:
                                        pass
                                st.session_state["source_viewer"] = payload
                                st.session_state["viewer_document_id"] = (
                                    citation.document_id
                                )
                                st.session_state["viewer_page"] = (
                                    citation.page_number or 1
                                )
                                st.session_state["active_tab"] = "Evidence"
                                st.rerun()
                    for item_issue in finding.issues:
                        st.caption(item_issue)

                if len(findings) > max_visible:
                    if st.button(
                        f"Show more in {title}",
                        key=f"workspace_more_{section_id}",
                    ):
                        st.session_state[f"workspace_visible_{section_id}"] = (
                            max_visible + 25
                        )
                        st.rerun()

            if workspace.unsupported_items:
                with st.expander(
                    f"Unsupported or insufficient ({len(workspace.unsupported_items)})",
                    expanded=False,
                ):
                    for item in workspace.unsupported_items:
                        st.text(item)

            question_result = st.session_state.get("vtx_question_result")
            if question_result is not None:
                with st.expander("Question answer", expanded=True):
                    if question_result.parse_status != "structured":
                        st.error("The answer could not be validated against citations.")
                    if question_result.answer_summary:
                        st.write(question_result.answer_summary)
                        st.caption("Treat this as a draft answer — verify against sources.")


# ---------------------------------------------------------------------------
# EVIDENCE
# ---------------------------------------------------------------------------
elif active_tab == "Evidence":
    render_page_intro(
        "Evidence",
        "Source review",
        "Inspect original documents and confirm passages cited in Analysis.",
        aside=f"{len(case_documents)} document(s)",
    )

    viewer = st.session_state.get("source_viewer")
    if (
        not viewer
        and st.session_state.get("viewer_document_id")
        and selected_case is not None
    ):
        try:
            document = database.get_document(st.session_state["viewer_document_id"])
            st.session_state["source_viewer"] = {
                "document_id": document.id,
                "document_name": document.original_filename,
                "page_number": 1 if document.file_type == "pdf" else None,
                "matched_passage": "",
                "storage_location": document.storage_location,
                "file_type": document.file_type,
                "page_text": "",
                "citation_label": document.original_filename,
            }
            viewer = st.session_state["source_viewer"]
        except Exception:
            st.session_state["viewer_document_id"] = None

    if not viewer and case_documents:
        st.markdown(
            '<p class="vtx-heading">Choose a document</p>',
            unsafe_allow_html=True,
        )
        for document in case_documents:
            ext = file_extension_label(document.original_filename)
            st.markdown(
                f"""
                <div class="vtx-doc">
                  <span class="vtx-doc-icon">{html.escape(ext)}</span>
                  <span>
                    <div class="vtx-doc-name">{html.escape(document.original_filename)}</div>
                    <div class="vtx-meta">{html.escape(format_bytes(document.file_size))} · {html.escape(format_date(document.uploaded_at))}</div>
                  </span>
                </div>
                """,
                unsafe_allow_html=True,
            )
            if st.button(
                f"Open {document.original_filename}",
                key=f"evidence_open_{document.id}",
                use_container_width=True,
                type="primary",
            ):
                st.session_state["viewer_document_id"] = document.id
                st.session_state["viewer_page"] = 1
                st.session_state["source_viewer"] = {
                    "document_id": document.id,
                    "document_name": document.original_filename,
                    "page_number": 1 if document.file_type == "pdf" else None,
                    "matched_passage": "",
                    "storage_location": document.storage_location,
                    "file_type": document.file_type,
                    "page_text": "",
                    "citation_label": document.original_filename,
                }
                st.rerun()

    if not viewer:
        if not case_documents:
            render_empty_desk(
                "No documents to review",
                "Import files under Cases first, then open them here to inspect pages and citations.",
            )
            if st.button("Go to Cases", type="primary", key="evidence_goto_cases"):
                st.session_state["active_tab"] = "Cases"
                st.rerun()
    else:
        document_name = viewer.get("document_name") or "Document"
        document_id = viewer.get("document_id")
        storage_location = viewer.get("storage_location") or ""
        file_type = (viewer.get("file_type") or "").lower()
        page_number = int(
            st.session_state.get("viewer_page") or viewer.get("page_number") or 1
        )
        file_size = None
        uploaded_at = ""

        if document_id:
            try:
                document = database.get_document(document_id)
                storage_location = document.storage_location or storage_location
                file_type = document.file_type or file_type
                document_name = document.original_filename or document_name
                file_size = document.file_size
                uploaded_at = document.uploaded_at
            except Exception:
                pass

        page_total = pdf_page_count(storage_location) if file_type == "pdf" else None
        if page_total:
            page_number = max(1, min(page_number, page_total))
            st.session_state["viewer_page"] = page_number

        meta_bits = []
        if file_size is not None:
            meta_bits.append(format_bytes(file_size))
        if file_type:
            meta_bits.append(file_type)
        if uploaded_at:
            meta_bits.append(format_date(uploaded_at))

        st.markdown(
            f"""
            <div class="vtx-panel">
              <p class="vtx-panel-title">{html.escape(document_name)}</p>
              <p class="vtx-panel-sub">{" · ".join(html.escape(bit) for bit in meta_bits) or "Document preview"}</p>
            </div>
            """,
            unsafe_allow_html=True,
        )

        open_col, close_col = st.columns(2)
        with open_col:
            if st.button(
                "Open original file",
                use_container_width=True,
                key="viewer_open_original",
                disabled=not storage_location or not Path(storage_location).is_file(),
            ):
                try:
                    subprocess.run(["open", storage_location], check=False)
                except Exception:
                    st.error("Unable to open document")
        with close_col:
            if st.button("Back to document list", use_container_width=True, key="viewer_close"):
                st.session_state.pop("source_viewer", None)
                st.session_state["viewer_document_id"] = None
                st.rerun()

        search_query = st.text_input(
            "Search extracted text",
            key="viewer_search",
            placeholder="Find a word or phrase in this document…",
        )

        if page_total:
            nav_a, nav_b, nav_c, nav_d = st.columns(4)
            with nav_a:
                if st.button(
                    "Previous page",
                    use_container_width=True,
                    disabled=page_number <= 1,
                    key="viewer_prev",
                ):
                    st.session_state["viewer_page"] = page_number - 1
                    st.rerun()
            with nav_b:
                if st.button(
                    "Next page",
                    use_container_width=True,
                    disabled=page_number >= page_total,
                    key="viewer_next",
                ):
                    st.session_state["viewer_page"] = page_number + 1
                    st.rerun()
            with nav_c:
                if st.button("Zoom out", use_container_width=True, key="viewer_zoom_out"):
                    st.session_state["viewer_zoom"] = max(
                        0.75, float(st.session_state.get("viewer_zoom", 1.5)) - 0.25
                    )
                    st.rerun()
            with nav_d:
                if st.button("Zoom in", use_container_width=True, key="viewer_zoom_in"):
                    st.session_state["viewer_zoom"] = min(
                        3.5, float(st.session_state.get("viewer_zoom", 1.5)) + 0.25
                    )
                    st.rerun()
            st.caption(f"Page {page_number} of {page_total}")

        if viewer.get("matched_passage"):
            st.markdown(
                f'<div class="vtx-excerpt">{html.escape(viewer["matched_passage"])}</div>',
                unsafe_allow_html=True,
            )

        page_text = viewer.get("page_text") or ""
        if document_id and not page_text:
            records = database.list_extracted_text(document_id)
            for record in records:
                if page_total and record.page_number == page_number:
                    page_text = record.text_content
                    break
            if not page_text and records:
                page_text = records[0].text_content

        image_bytes = None
        if file_type == "pdf" and storage_location:
            image_bytes = render_pdf_page_image(
                storage_location,
                page_number,
                zoom=float(st.session_state.get("viewer_zoom", 1.5)),
            )

        if image_bytes:
            st.image(image_bytes, use_container_width=True)
        if page_text:
            if search_query.strip():
                needle = search_query.strip()
                if needle.casefold() in page_text.casefold():
                    st.success(f"Found “{needle}” in visible text.")
                else:
                    st.warning(f"“{needle}” not found in the visible text.")
            st.markdown(
                f'<div class="vtx-viewer"><pre>{html.escape(page_text)}</pre></div>',
                unsafe_allow_html=True,
            )
        elif not image_bytes:
            st.caption("No preview available for this document.")


# ---------------------------------------------------------------------------
# CHAT — grounded case Q&A (companion conversation surface)
# ---------------------------------------------------------------------------
elif active_tab == "Chat":
    render_page_intro(
        "Chat",
        "Ask about this case",
        "Query your documents in plain language. Answers stay grounded in local evidence with citations when possible.",
        aside="Local model only",
    )

    if selected_case is None:
        render_empty_desk(
            "No case selected",
            "Open Cases, choose or create a case, import documents, then return here to ask questions.",
        )
        if st.button("Go to Cases", type="primary", key="chat_goto_cases"):
            st.session_state["active_tab"] = "Cases"
            st.rerun()
    else:
        chat_left, chat_main = st.columns([0.85, 2.4], gap="large")
        evidence_units = _build_evidence_units_for_case()
        evidence_context = format_evidence_context(evidence_units)

        with chat_left:
            st.markdown(
                '<div class="vtx-rail" style="height:0;overflow:hidden"></div>'
                '<p class="vtx-section-label">Context</p>'
                '<p class="vtx-hint">Chat uses extracted text from this case only.</p>',
                unsafe_allow_html=True,
            )
            st.markdown(
                f'<p class="vtx-status {"ok" if connection.connected else "err"}">'
                f"{html.escape(connection.message)}</p>",
                unsafe_allow_html=True,
            )
            if installed_models:
                chat_model = st.selectbox(
                    "Model",
                    installed_models,
                    index=default_index,
                    key="vtx_chat_model",
                )
            else:
                chat_model = ""
                st.warning("Install a local Ollama model to chat.")

            st.caption(f"{len(evidence_units)} evidence unit(s) available")
            if not evidence_units:
                st.markdown(
                    '<p class="vtx-hint">Import and extract documents under Cases before chatting.</p>',
                    unsafe_allow_html=True,
                )
            if st.button("Clear chat", use_container_width=True, key="vtx_chat_clear"):
                clear_chat(settings.data_dir, selected_case.id)
                st.session_state.pop("vtx_chat_pending", None)
                st.rerun()
            if st.button("Open Evidence", use_container_width=True, key="vtx_chat_to_evidence"):
                st.session_state["active_tab"] = "Evidence"
                st.rerun()

        with chat_main:
            messages = load_chat(settings.data_dir, selected_case.id)
            st.markdown(
                '<p class="vtx-chat-note">Answers are not legal advice. Verify citations in Evidence before relying on them.</p>',
                unsafe_allow_html=True,
            )

            if not messages:
                st.markdown(
                    """
                    <div class="vtx-empty">
                      <h3>Start a grounded conversation</h3>
                      <p>Ask what the documents say about dates, parties, obligations, or conflicts.</p>
                    </div>
                    <div class="vtx-suggest">
                      <span class="vtx-suggest-item">What are the key dates?</span>
                      <span class="vtx-suggest-item">Who are the parties?</span>
                      <span class="vtx-suggest-item">What obligations are stated?</span>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

            for message in messages:
                with st.chat_message(message.role):
                    st.markdown(message.content)
                    if message.role == "assistant" and message.citations:
                        for citation in message.citations:
                            label = citation.get("label") or citation.get("document_name") or "Source"
                            st.caption(f"Source: {label}")
                            cite_key = (
                                f"chat_open_{message.message_id}_"
                                f"{citation.get('document_id','')}_{citation.get('page_number','')}"
                            )
                            if citation.get("document_id") and st.button(
                                f"Open {label}",
                                key=cite_key,
                            ):
                                st.session_state["viewer_document_id"] = citation["document_id"]
                                st.session_state["viewer_page"] = int(
                                    citation.get("page_number") or 1
                                )
                                st.session_state["source_viewer"] = {
                                    "document_id": citation["document_id"],
                                    "document_name": citation.get("document_name") or label,
                                    "page_number": citation.get("page_number"),
                                    "matched_passage": citation.get("matched_passage")
                                    or citation.get("quoted_passage")
                                    or "",
                                    "storage_location": citation.get("storage_location") or "",
                                    "file_type": citation.get("file_type") or "",
                                    "page_text": "",
                                    "citation_label": label,
                                }
                                st.session_state["active_tab"] = "Evidence"
                                st.rerun()
                    for issue in message.issues:
                        st.caption(issue)

            prompt = st.chat_input(
                "Ask a question about this case…",
                disabled=not connection.connected
                or not chat_model
                or not evidence_units
                or selected_case is None,
            )
            if prompt and selected_case is not None:
                try:
                    with st.status("Answering from local evidence…", expanded=True) as status:
                        status.write(f"Model: {chat_model}")
                        status.write(f"Evidence units: {len(evidence_units)}")
                        chat_prompt = build_evidence_prompt(prompt, evidence_context)
                        result = ollama.generate(
                            chat_model,
                            chat_prompt,
                            temperature=0.0,
                        )
                        status.write("Validating citations…")
                        analysis = verify_analysis(result.response, evidence_units)
                        answer = (
                            analysis.answer_summary.strip()
                            if analysis.answer_summary
                            else (
                                analysis.findings[0].claim
                                if analysis.findings
                                else result.response.strip()
                            )
                        )
                        citation_payloads = []
                        for finding in analysis.findings:
                            for citation in finding.citations:
                                citation_payloads.append(
                                    {
                                        "document_id": citation.document_id,
                                        "document_name": citation.document_name,
                                        "page_number": citation.page_number,
                                        "quoted_passage": citation.quoted_passage,
                                        "matched_passage": citation.matched_passage,
                                        "storage_location": citation.storage_location,
                                        "file_type": citation.file_type,
                                        "label": citation_link_label(citation),
                                        "verification_status": citation.verification_status,
                                    }
                                )
                        issues = list(analysis.issues)
                        if analysis.parse_status != "structured":
                            issues.append(
                                "Response could not be fully structured; treat carefully."
                            )
                        messages = append_exchange(
                            messages,
                            question=prompt,
                            answer=answer,
                            model=result.model,
                            citations=citation_payloads,
                            issues=issues,
                        )
                        save_chat(settings.data_dir, selected_case.id, messages)
                        status.update(label="Answer ready", state="complete")
                    st.rerun()
                except OllamaCancelledError as exc:
                    st.warning(str(exc))
                except OllamaError as exc:
                    st.error(str(exc))
                except Exception:
                    logger.exception("Case chat failed")
                    st.error("Chat failed. Check the application log.")
