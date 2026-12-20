from frontend.styles import get_black_major_theme_css
import streamlit as st

def inject_custom_theme():
    """Inject polished obsidian black major theme CSS into the Streamlit app."""
    st.markdown(get_black_major_theme_css(), unsafe_allow_html=True)

def render_header():
    """Render the project header banner with obsidian black aesthetic."""
    st.markdown(
        """
        <div class="hero-banner">
            <div class="hero-eyebrow">Research workspace</div>
            <div class="hero-title">Research Paper RAG Project</div>
            <p class="hero-subtitle">
                Ask questions across your papers, trace every answer to evidence, and verify claims against the literature.
            </p>
            <div class="hero-chip-row">
                <span class="hero-chip hero-chip-live">● Evidence-aware answers</span>
                <span class="hero-chip">⌕ PDF retrieval</span>
                <span class="hero-chip">✓ Claim verification</span>
            </div>
        </div>
        """,
        unsafe_allow_html=True
    )
