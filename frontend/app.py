import streamlit as st
import os
import sys
import datetime
import uuid

# Ensure project root is in python path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from frontend.api_client import (
    check_backend_health,
    check_document_status,
    upload_documents_stream,
    stream_chat,
    compute_files_hash,
    save_user_sessions_to_backend,
)
from frontend.components import (
    inject_custom_theme,
    render_header,
    render_session_sidebar,
    render_document_management_card,
    render_welcome_screen,
    render_chat_history,
    render_message_turn,
    normalize_markdown_and_latex,
    render_verdict_badge,
    render_grounding_badge,
    render_sources_section,
)

# Streamlit Page Setup
st.set_page_config(
    page_title="Research Paper RAG Project",
    layout="wide",
    page_icon="📄"
)

# Inject obsidian black styling
inject_custom_theme()

# Initialize User & Multi-Session Conversation History
# Generate unique guest identity per visitor so new arrivals always get a fresh conversation
if "username" not in st.session_state:
    st.session_state.username = f"guest_{uuid.uuid4().hex[:6]}"

if "sessions" not in st.session_state:
    init_id = f"session_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:4]}"
    fresh_session = {
        "title": "New Research Chat",
        "messages": [],
        "created_at": datetime.datetime.now().strftime("%b %d, %H:%M")
    }
    st.session_state.sessions = {init_id: fresh_session}
    st.session_state.current_session_id = init_id

if "uploaded_hashes" not in st.session_state:
    st.session_state.uploaded_hashes = {}
if "pdf_bytes_maps" not in st.session_state:
    st.session_state.pdf_bytes_maps = {}

# Sidebar Conversation History Navigation
active_session_id = render_session_sidebar()
if active_session_id not in st.session_state.sessions:
    st.session_state.sessions[active_session_id] = {
        "title": "New Research Chat",
        "messages": [],
        "created_at": datetime.datetime.now().strftime("%b %d, %H:%M")
    }
active_session = st.session_state.sessions[active_session_id]
document_state_key = f"{st.session_state.username}:{active_session_id}"


# Main Header Banner
render_header()

# Check FastAPI Backend Connectivity (cached with 10s TTL to avoid blocking reruns)
@st.cache_data(ttl=10)
def cached_backend_health():
    return check_backend_health()

is_backend_online, backend_msg = cached_backend_health()
if not is_backend_online:
    st.warning(
        f"⚠️ **FastAPI Backend Offline:** {backend_msg}\n\n"
        "Start the backend server in your terminal: `uvicorn api:app --reload --port 8000`"
    )

connection_label = "Backend connected" if is_backend_online else "Backend offline"
connection_class = "hero-chip-live" if is_backend_online else "grounding-badge-low"
st.markdown(
    f'<div class="hero-chip {connection_class}" style="display:inline-flex; margin: 0 0 12px;">● {connection_label}</div>',
    unsafe_allow_html=True,
)

# Multiple PDF Document Uploader Section
with st.container():
    st.markdown('<div class="workspace-label">Build your evidence set</div>', unsafe_allow_html=True)
    st.markdown(
        "<div style='color:#cbd5e1; font-size:14px; margin-bottom:8px;'>Upload research papers for this conversation</div>"
        "<div style='color:#94a3b8; font-size:12px; margin-bottom:10px;'>PDFs stay scoped to the active chat and appear in citations when they support an answer.</div>",
        unsafe_allow_html=True,
    )
    uploaded_files = st.file_uploader(
        "Upload Research Papers (Multiple PDF Support)",
        type=["pdf"],
        accept_multiple_files=True,
        help="Upload one or multiple research papers to query and cross-examine.",
        key=f"pdf_uploader_{document_state_key}",
    )

    if uploaded_files:
        current_hash = compute_files_hash(uploaded_files)
        # Cache raw bytes for interactive visual page rendering and citation previews
        pending_pdf_bytes = {
            f.name: (f.getvalue() if hasattr(f, "getvalue") else f.read())
            for f in uploaded_files
        }
        indexed_hash = st.session_state.uploaded_hashes.get(document_state_key)

        # If files are uploaded but backend reports no active retriever for thread, clear hash to trigger auto re-indexing
        if is_backend_online and indexed_hash:
            has_retriever = check_document_status(
                username=st.session_state.username,
                session_id=st.session_state.current_session_id
            )
            if not has_retriever:
                st.session_state.uploaded_hashes.pop(document_state_key, None)
                indexed_hash = None

        if indexed_hash != current_hash:
            if not is_backend_online:
                st.error("Cannot upload documents: FastAPI backend is unreachable. Start the backend first.")
            else:
                header_slot = st.empty()
                progress_slot = st.empty()
                metrics_slot = st.empty()
                caption_slot = st.empty()

                completed_chunks = 0
                completed_requests_cnt = 0
                total_requests_cnt = 0

                try:
                    for event in upload_documents_stream(
                        uploaded_files,
                        session_id=st.session_state.current_session_id,
                        username=st.session_state.username,
                    ):
                        ev_type = event.get("type")

                        if ev_type == "progress":
                            stage = event.get("stage", "parsing")
                            pct = float(event.get("percent", 0.0)) / 100.0
                            pct_clamped = min(1.0, max(0.0, pct))

                            if stage == "parsing":
                                header_slot.markdown("### ⚡ **Processing documents…**")
                                progress_slot.progress(pct_clamped)
                                metrics_slot.empty()
                                with metrics_slot.container():
                                    col1, col2 = st.columns(2)
                                    col1.markdown("**Status:** Extracting text & structure…")
                                    col2.markdown("**Status:** Checking vector cache…")
                                caption_slot.caption(
                                    "ℹ️ *Extracting text & layout from research papers. Dynamic estimates will appear if embedding is required.*"
                                )
                            else:
                                completed = event.get("completed_requests", 0)
                                total_reqs = event.get("total_requests", 1)
                                est_rem = event.get("estimated_remaining_seconds", 0.0)
                                elapsed = event.get("elapsed_seconds", 0.0)
                                rate = event.get("rate_seconds_per_req", 1.07)
                                chunks = event.get("total_chunks", 0)
                                chunk_size = event.get("chunk_size", 10)

                                completed_requests_cnt = completed
                                total_requests_cnt = total_reqs

                                header_slot.markdown("### ⚡ **Generating embeddings…**")
                                progress_slot.progress(pct_clamped)
                                metrics_slot.empty()
                                with metrics_slot.container():
                                    col1, col2, col3 = st.columns(3)
                                    col1.metric(
                                        label="Embedding Requests",
                                        value=f"{completed} of {total_reqs} completed",
                                        delta=f"{pct * 100:.0f}%"
                                    )
                                    col2.metric(
                                        label="Estimated time remaining",
                                        value=f"~{est_rem:.1f}s" if est_rem > 0 else "Finishing...",
                                        delta=f"Elapsed: {elapsed:.1f}s" if elapsed > 0 else f"~{rate:.2f}s/req"
                                    )
                                    col3.metric(
                                        label="Document Chunks",
                                        value=f"{chunks} chunks",
                                        delta=f"{chunk_size} chunks/req"
                                    )
                                caption_slot.caption(
                                    "ℹ️ **Note:** *Completion time is an estimate based on tested Nomic Embed Text v1.5 API latency (~1.07s/request baseline at ~0.93 req/s). "
                                    "Network delays, document length, server load, retries, and concurrent users can affect actual duration.*"
                                )

                        elif ev_type == "completed":
                            st.session_state.pdf_bytes_maps[document_state_key] = pending_pdf_bytes
                            completed_chunks = event.get("chunks_indexed", 0)
                            st.session_state.uploaded_hashes[document_state_key] = current_hash

                            # Completely remove progress bar, metrics, and caption slots
                            progress_slot.empty()
                            metrics_slot.empty()
                            caption_slot.empty()

                            if total_requests_cnt > 0:
                                header_slot.success(
                                    f"✅ **Indexing complete!** Successfully generated embeddings and indexed {completed_chunks} chunks "
                                    f"({total_requests_cnt} requests) using Nomic Embed Text v1.5."
                                )
                            else:
                                header_slot.success(
                                    f"✅ **Documents ready!** Successfully loaded and verified {completed_chunks} chunks from Qdrant Cloud (cached)."
                                )
                            st.toast(f"Ready: {len(uploaded_files)} paper(s) ({completed_chunks} chunks)", icon="📄")

                        elif ev_type == "error":
                            err_msg = event.get("error", "Unknown ingestion error")
                            progress_slot.empty()
                            metrics_slot.empty()
                            caption_slot.empty()
                            header_slot.error(f"❌ **Embedding Error:** {err_msg}")
                            break

                except Exception as ingest_err:
                    progress_slot.empty()
                    metrics_slot.empty()
                    caption_slot.empty()
                    header_slot.error(f"❌ **Unable to process uploaded PDFs:** {ingest_err}")

        if st.session_state.uploaded_hashes.get(document_state_key) != current_hash:
            st.warning("The selected PDFs are not ready. Retry the upload or remove them before asking a question.")
            st.stop()
        render_document_management_card(uploaded_files)

st.markdown("<div style='margin-bottom: 20px;'></div>", unsafe_allow_html=True)

# Conversation Turns Render
current_messages = active_session.get("messages", [])

if not current_messages:
    render_welcome_screen()
else:
    render_chat_history(
        current_messages,
        pdf_bytes_map=st.session_state.pdf_bytes_maps.get(document_state_key),
    )

# Chat Input Bar
query_to_run = st.chat_input("Ask a research question or verify an academic claim...")

if query_to_run and query_to_run.strip():
    if not is_backend_online:
        st.error("Cannot send query: FastAPI backend is offline. Please start it with: `uvicorn api:app --reload --port 8000`")
    else:
        # Update session title if default
        if active_session.get("title") == "New Research Chat":
            clean_title = query_to_run.strip()
            if len(clean_title) > 32:
                clean_title = clean_title[:32] + "..."
            active_session["title"] = clean_title

        # Append user turn to history & render
        active_session["messages"].append({"role": "user", "content": query_to_run})
        if not save_user_sessions_to_backend(st.session_state.username, st.session_state.sessions):
            st.warning("Could not save chat history. Your changes may be lost on reload.")
        render_message_turn(role="user", content=query_to_run)

        # Stream assistant response live from FastAPI SSE stream
        with st.chat_message("assistant"):
            badges_placeholder = st.empty()
            status_placeholder = st.empty()
            response_placeholder = st.empty()
            sources_placeholder = st.empty()

            meta = {
                "sources": None,
                "claim_analysis": None,
                "groundedness": None,
                "answer": "",
                "completed": False,
                "status_cleared": False,
            }

            status_placeholder.markdown("🔍 *Analyzing query and planning research retrieval...*")

            def stream_tokens():
                for event in stream_chat(
                    query_to_run,
                    session_id=active_session_id,
                    username=st.session_state.username
                ):
                    ev_type = event.get("type")
                    if ev_type == "status":
                        node = event.get("node")
                        status_text = None
                        if node == "router":
                            status_text = "🧭 *Routing query: evaluating claim and paper context...*"
                        elif node in ("agent_node", "new_query_to_agent"):
                            status_text = "🤖 *Planning retrieval strategy...*"
                        elif node in ("execute_tools", "retrieve"):
                            status_text = "📚 *Searching indexed paper passages & literature...*"
                        elif node in ("relevancy_check", "grade_documents"):
                            status_text = "🔍 *Evaluating retrieved paper passages for relevance...*"
                        elif node == "query_rewrite":
                            status_text = "🔄 *Reformulating query with academic nomenclature...*"
                        elif node in ("claim_verification", "claim_web_search", "claim_analysis"):
                            status_text = "⚖️ *Verifying factual claim against scientific literature...*"
                        elif node == "generate_answer":
                            status_text = "✍️ *Synthesizing verified response with academic citations...*"
                        elif node == "format_answer":
                            status_text = "✨ *Compiling citations and evidence badges...*"

                        if status_text:
                            status_placeholder.markdown(status_text)
                    elif ev_type == "token":
                        if not meta["status_cleared"]:
                            status_placeholder.empty()
                            meta["status_cleared"] = True
                        token_content = event.get("content", "")
                        if isinstance(token_content, list):
                            parts = [item.get("text", str(item)) if isinstance(item, dict) else str(item) for item in token_content]
                            token_content = "".join(parts)
                        yield str(token_content)
                    elif ev_type == "final":
                        if not meta["status_cleared"]:
                            status_placeholder.empty()
                            meta["status_cleared"] = True
                        meta["sources"] = event.get("sources")
                        meta["claim_analysis"] = event.get("claim_analysis")
                        metadata_dict = event.get("metadata", {})
                        meta["groundedness"] = event.get("groundedness") or metadata_dict.get("groundedness")
                        raw_ans = event.get("answer", "")
                        if isinstance(raw_ans, list):
                            raw_ans = "".join(item.get("text", str(item)) if isinstance(item, dict) else str(item) for item in raw_ans)
                        meta["answer"] = str(raw_ans or "")
                        meta["completed"] = True
                    elif ev_type == "error":
                        if not meta["status_cleared"]:
                            status_placeholder.empty()
                            meta["status_cleared"] = True
                        st.error(f"Backend Streaming Error: {event.get('error')}")

            try:
                full_response = response_placeholder.write_stream(stream_tokens())
                if isinstance(full_response, list):
                    full_response = "".join(item.get("text", str(item)) if isinstance(item, dict) else str(item) for item in full_response)
                full_response = str(full_response or "")
                status_placeholder.empty()
                if meta.get("answer"):
                    full_response = meta["answer"]
                
                # Smoothly render normalized markdown/latex without empty() flash
                if full_response and meta["completed"]:
                    response_placeholder.markdown(
                        normalize_markdown_and_latex(full_response),
                        unsafe_allow_html=False
                    )
            except Exception as stream_err:
                st.error(f"Stream error: {stream_err}")
                full_response = ""

            # Render top badges in badges_placeholder so they stay on top smoothly without layout jump
            if meta.get("claim_analysis") or meta.get("groundedness"):
                with badges_placeholder.container():
                    if meta.get("claim_analysis"):
                        render_verdict_badge(meta["claim_analysis"])
                    if meta.get("groundedness"):
                        render_grounding_badge(meta["groundedness"])

            # Render source citations with quote highlights and interactive page previews
            if meta.get("sources"):
                live_key_prefix = f"live_{len(active_session['messages'])}"
                with sources_placeholder.container():
                    render_sources_section(
                        meta["sources"],
                        pdf_bytes_map=st.session_state.pdf_bytes_maps.get(document_state_key),
                        key_prefix=live_key_prefix
                    )

            # Persist assistant turn to active session messages & Upstash Redis
            if full_response and meta["completed"]:
                active_session["messages"].append({
                    "role": "assistant",
                    "content": full_response,
                    "sources": meta.get("sources"),
                    "claim_analysis": meta.get("claim_analysis"),
                    "groundedness": meta.get("groundedness")
                })
                if not save_user_sessions_to_backend(st.session_state.username, st.session_state.sessions):
                    st.warning("Could not save chat history. Your changes may be lost on reload.")


