from __future__ import annotations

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


st.set_page_config(page_title="Veritaxon", page_icon="⚖", layout="wide")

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

st.title("Veritaxon")
st.caption("Private, local-first legal intelligence platform")

page = st.sidebar.radio("Navigation", ["Cases", "Documents", "Findings", "Settings"])

if page == "Cases":
    st.header("Cases")

    with st.expander("Create case", expanded=False):
        with st.form("create_case"):
            name = st.text_input("Case name")
            description = st.text_area("Description")
            submitted = st.form_submit_button("Create")
            if submitted:
                try:
                    case = database.create_case(name, description)
                    logger.info("Created case id=%s", case.id)
                    st.success(f"Created case: {case.name}")
                    st.rerun()
                except ValueError as exc:
                    st.error(str(exc))
                except Exception:
                    logger.exception("Failed to create case")
                    st.error("The case could not be created. Check the application log.")

    st.subheader("Existing cases")
    try:
        cases = database.list_cases()
    except Exception:
        logger.exception("Failed to list cases")
        st.error("Cases could not be loaded. Check the application log.")
    else:
        if not cases:
            st.info("No cases exist yet.")
        else:
            case_options = {f"{case.id}: {case.name}": case.id for case in cases}
            selected_label = st.selectbox("Open case", list(case_options))
            selected_id = case_options[selected_label]

            try:
                selected_case = database.get_case(selected_id)
            except LookupError:
                st.error("The selected case no longer exists.")
            except Exception:
                logger.exception("Failed to open case id=%s", selected_id)
                st.error("The selected case could not be loaded. Check the application log.")
            else:
                st.subheader("Selected case")
                st.text(selected_case.name)
                st.caption(f"Case ID: {selected_case.id} • Created: {selected_case.created_at}")
                st.caption(f"Updated: {selected_case.updated_at}")
                if selected_case.description:
                    st.text(selected_case.description)

                with st.expander("Update selected case", expanded=False):
                    with st.form("update_case"):
                        updated_name = st.text_input("Case name", value=selected_case.name)
                        updated_description = st.text_area("Description", value=selected_case.description)
                        update_submitted = st.form_submit_button("Save changes")
                        if update_submitted:
                            try:
                                updated_case = database.update_case(
                                    selected_case.id,
                                    updated_name,
                                    updated_description,
                                )
                                logger.info("Updated case id=%s", updated_case.id)
                                st.success(f"Updated case: {updated_case.name}")
                                st.rerun()
                            except ValueError as exc:
                                st.error(str(exc))
                            except LookupError:
                                st.error("The selected case no longer exists.")
                            except Exception:
                                logger.exception("Failed to update case id=%s", selected_case.id)
                                st.error("The case could not be updated. Check the application log.")

                st.subheader("Delete selected case")
                confirm_key = f"confirm_delete_case_{selected_case.id}"
                delete_confirmed = st.checkbox(
                    "I understand this deletes the case and its stored documents",
                    key=confirm_key,
                )
                if st.button("Delete case", key=f"delete_case_{selected_case.id}", disabled=not delete_confirmed):
                    try:
                        result = document_service.delete_case(selected_case.id)
                        if result.success:
                            logger.info("Deleted case id=%s and %s stored documents", selected_case.id, result.deleted_file_count)
                            st.success("Case and stored documents deleted.")
                            st.rerun()
                        else:
                            logger.error("Case deletion cleanup incomplete for case id=%s: %s files failed", selected_case.id, result.failed_file_count)
                            st.error("Case was not deleted because physical document cleanup was incomplete.")
                    except LookupError:
                        st.error("The selected case no longer exists.")
                    except DocumentStorageError as exc:
                        logger.exception("Physical cleanup failed for deleted case id=%s", selected_case.id)
                        st.error(str(exc))
                    except Exception:
                        logger.exception("Failed to delete case id=%s", selected_case.id)
                        st.error("The case could not be deleted. Check the application log.")

elif page == "Documents":
    from app.extraction import DocumentExtractor, ExtractionError

    st.header("Documents")
    st.caption("Documents stay on this computer. Nothing is uploaded to external services.")

    try:
        cases = database.list_cases()
    except Exception:
        logger.exception("Failed to list cases")
        st.error("Cases could not be loaded. Check the application log.")
    else:
        if not cases:
            st.info("Create a case before uploading documents.")
        else:
            case_options = {f"{case.id}: {case.name}": case.id for case in cases}
            selected_label = st.selectbox("Case", list(case_options), key="document_case")
            selected_id = case_options[selected_label]

            st.subheader("Import documents")
            uploads = st.file_uploader(
                "Drag and drop PDFs here, or browse to select files",
                type=["pdf", "docx", "txt"],
                accept_multiple_files=True,
                help=(
                    f"Multiple files accepted. Maximum "
                    f"{settings.max_upload_bytes // (1024 * 1024)} MB per file. "
                    "Stored and processed locally only."
                ),
            )

            if uploads:
                for uploaded in uploads:
                    try:
                        document = document_service.upload(
                            selected_id,
                            uploaded.name,
                            uploaded.getvalue(),
                        )
                        try:
                            stored_records = DocumentExtractor(database).extract_and_store(document.id)
                            refreshed = database.get_document(document.id)
                            if refreshed.extraction_status == "needs_ocr":
                                st.warning(
                                    f"Stored: {document.original_filename}. "
                                    "Identified as a scanned document that requires OCR."
                                )
                            elif refreshed.extraction_status == "partial":
                                st.warning(
                                    f"Stored: {document.original_filename}. "
                                    "Some pages require OCR; extractable text was saved for the rest."
                                )
                            else:
                                st.success(
                                    f"Stored and extracted: {document.original_filename} "
                                    f"({len(stored_records)} text unit(s))"
                                )
                        except ExtractionError as exc:
                            st.warning(f"Stored: {document.original_filename}. Extraction: {exc}")
                    except InvalidDocumentError as exc:
                        st.error(f"{safe_display_filename(uploaded.name)}: {exc}")
                    except DuplicateDocumentError as exc:
                        st.warning(f"{safe_display_filename(uploaded.name)}: {exc}")
                    except LookupError:
                        st.error("The selected case no longer exists.")
                    except DocumentStorageError as exc:
                        logger.exception("Document storage failed")
                        st.error(f"{safe_display_filename(uploaded.name)}: {exc}")
                    except Exception:
                        logger.exception("Unexpected document upload failure")
                        st.error(f"{safe_display_filename(uploaded.name)}: the document could not be stored.")

            st.subheader("Case documents")
            try:
                documents = document_service.list_documents(selected_id)
            except LookupError:
                st.error("The selected case no longer exists.")
            except Exception:
                logger.exception("Failed to list documents")
                st.error("Documents could not be loaded. Check the application log.")
            else:
                if not documents:
                    st.info("No documents uploaded for this case.")
                else:
                    for document in documents:
                        with st.container(border=True):
                            st.text(document.original_filename)
                            st.caption(
                                f"ID: {document.id} • Type: {document.file_type.upper()} • "
                                f"Size: {document.file_size} bytes • Uploaded: {document.uploaded_at}"
                            )
                            st.caption(f"Storage status: {document.processing_status}")
                            extraction_note = document.extraction_status
                            if document.extraction_error:
                                extraction_note = f"{extraction_note} — {document.extraction_error}"
                            st.caption(f"Extraction: {extraction_note}")

                            if document.extraction_status == "needs_ocr":
                                st.warning("Scanned document: OCR is required before text can be used.")
                            elif document.extraction_status == "partial":
                                st.warning("Some pages are scanned and require OCR.")

                            text_records = database.list_extracted_text(document.id)
                            selectable_records = [
                                record for record in text_records if record.text_content.strip()
                            ]
                            if selectable_records:
                                with st.expander("View extracted text", expanded=False):
                                    for record in selectable_records:
                                        if record.page_number is not None:
                                            heading = f"Page {record.page_number}"
                                        else:
                                            heading = record.source_label
                                        st.markdown(f"**{heading}**")
                                        st.text_area(
                                            heading,
                                            value=record.text_content,
                                            height=160,
                                            key=f"extracted_text_{document.id}_{record.id}",
                                            label_visibility="collapsed",
                                        )
                            elif document.extraction_status in {"needs_ocr", "partial"}:
                                st.caption("No selectable text is available until OCR is available.")

                            ocr_pages = [
                                record.page_number
                                for record in text_records
                                if record.requires_ocr and record.page_number is not None
                            ]
                            if ocr_pages:
                                page_list = ", ".join(str(page) for page in ocr_pages)
                                st.caption(f"Pages requiring OCR: {page_list}")

                            confirm_key = f"confirm_delete_document_{document.id}"
                            delete_confirmed = st.checkbox(
                                "Confirm removal of this document from the case",
                                key=confirm_key,
                            )
                            if st.button(
                                "Remove document",
                                key=f"delete_document_{document.id}",
                                disabled=not delete_confirmed,
                            ):
                                try:
                                    document_service.delete_document(document.id)
                                    logger.info("Deleted document id=%s from case id=%s", document.id, selected_id)
                                    st.success(f"Removed {document.original_filename}")
                                    st.rerun()
                                except LookupError:
                                    st.error("The document no longer exists.")
                                except DocumentStorageError as exc:
                                    logger.exception("Failed to delete document id=%s", document.id)
                                    st.error(str(exc))
                                except Exception:
                                    logger.exception("Unexpected document delete failure")
                                    st.error("The document could not be removed. Check the application log.")

elif page == "Findings":
    from app.ai_service import (
        DEFAULT_MODEL,
        OllamaError,
        OllamaService,
        build_evidence_prompt,
    )

    st.header("Local AI Findings")
    st.caption("Use extracted document evidence or a clearly labeled optional manual test context.")

    model = st.selectbox("Local model", [DEFAULT_MODEL, "gemma4:12b"])

    try:
        cases = database.list_cases()
    except Exception:
        logger.exception("Failed to list cases for evidence selection")
        st.error("Cases could not be loaded.")
        cases = []

    selected_evidence = ""
    if not cases:
        st.info("Create a case before selecting extracted evidence.")
    else:
        case_options = {f"{case.id}: {case.name}": case.id for case in cases}
        evidence_case_label = st.selectbox("Case evidence", list(case_options), key="evidence_case")
        evidence_case_id = case_options[evidence_case_label]

        try:
            available_documents = [
                document
                for document in database.list_documents(evidence_case_id)
                if document.extraction_status in {"extracted", "partial"}
            ]
        except Exception:
            logger.exception("Failed to list extracted documents")
            st.error("Extracted documents could not be loaded.")
            available_documents = []

        if not available_documents:
            st.info("No successfully extracted documents are available for this case.")
        else:
            document_options = {
                f"{document.original_filename} ({document.id})": document.id
                for document in available_documents
            }
            selected_labels = st.multiselect(
                "Extracted documents",
                list(document_options),
                default=list(document_options)[:1],
            )
            selected_document_ids = [document_options[label] for label in selected_labels]

            document_records = []
            selected_source_names = []
            for document_id in selected_document_ids:
                document = next(
                    (item for item in available_documents if item.id == document_id),
                    None,
                )
                if document is None:
                    continue
                text_records = [
                    record
                    for record in database.list_extracted_text(document_id)
                    if record.text_content.strip() and not record.requires_ocr
                ]
                if not text_records:
                    continue
                document_records.append((document.id, document.original_filename, text_records))
                selected_source_names.append(document.original_filename)

            st.subheader("Selected source material")
            if selected_source_names:
                for source_name in selected_source_names:
                    st.text(source_name)
            else:
                st.info("Select at least one extracted document.")

            from app.ai_service import build_evidence_context
            selected_evidence = build_evidence_context(document_records)

    manual_context = st.text_area(
        "Optional manual test context",
        value="",
        height=120,
        help="Optional synthetic text for testing only. Do not enter real client documents.",
    )

    evidence_context = selected_evidence
    if manual_context.strip():
        evidence_context = (
            evidence_context
            + "\n\nMANUAL TEST CONTEXT (SYNTHETIC ONLY):\n"
            + manual_context.strip()
        )

    question = st.text_input("Question")

    if st.button("Preview prompt"):
        if not question.strip():
            st.error("Enter a question before previewing the prompt.")
        else:
            try:
                from app.ai_service import build_evidence_prompt
                preview_prompt = build_evidence_prompt(question, evidence_context)
                with st.expander("Prompt preview", expanded=True):
                    st.text(preview_prompt)
            except OllamaError as exc:
                st.error(str(exc))

    if st.button("Generate local response", type="primary"):
        if not question.strip():
            st.error("Enter a question.")
        else:
            ollama = OllamaService(settings.ollama_host)
            try:
                from app.ai_service import build_evidence_prompt
                prompt = build_evidence_prompt(question, evidence_context)
                result = ollama.generate(model, prompt, temperature=0.0)
                st.subheader("Source material used")
                if 'selected_source_names' in locals() and selected_source_names:
                    for source_name in selected_source_names:
                        st.text(source_name)
                elif manual_context.strip():
                    st.text("Optional manual/synthetic context only")
                else:
                    st.text("No source material supplied")

                st.subheader("AI-generated findings")
                st.write(result.response)
                if result.eval_count and result.eval_duration_ns:
                    tokens_per_second = result.eval_count / (result.eval_duration_ns / 1e9)
                    st.caption(f"Model: {result.model} • Approximate generation speed: {tokens_per_second:.2f} tokens/sec")
                else:
                    st.caption(f"Model: {result.model}")
            except OllamaError as exc:
                st.error(str(exc))

else:
    st.header("Settings")
    st.text_input("Local Ollama host", value="Localhost only", disabled=True)
    st.text_input("Database location", value="Local private data directory", disabled=True)
    st.text_input("Document storage", value="Local private document directory", disabled=True)
    st.caption(f"Maximum upload size: {settings.max_upload_bytes // (1024 * 1024)} MB per file")
    st.caption("The application is configured to bind only to 127.0.0.1.")
    st.caption("Authentication and encryption are not implemented yet.")
