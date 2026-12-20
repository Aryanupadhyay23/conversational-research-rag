import streamlit as st

def render_welcome_screen():
    """Render modern welcome state when conversation has no messages."""
    st.markdown(
        """
        <div class="welcome-container">
            <div class="welcome-icon">📑</div>
            <div class="welcome-heading">Welcome to Research Paper RAG</div>
            <div class="welcome-desc">
                Drop in a paper to begin a focused workspace. Answers are synthesized from your documents and supported with page-level citations.
            </div>
            <div class="feature-grid">
                <div class="feature-card"><strong>📄 Upload papers</strong>Index one or more PDFs for this chat.</div>
                <div class="feature-card"><strong>⌕ Ask naturally</strong>Explore methods, results, and comparisons.</div>
                <div class="feature-card"><strong>🛡 Verify claims</strong>See evidence and confidence at a glance.</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True
    )
