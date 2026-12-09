"""Veritaxon visual system — professional local legal intelligence workspace."""

from __future__ import annotations

from pathlib import Path

import streamlit as st

_ASSETS = Path(__file__).resolve().parent / "assets"
_FONT_CSS_PATH = _ASSETS / "fonts" / "wireframe_fonts.css"
_SCALES_SVG = _ASSETS / "scales.svg"


def _font_face_css() -> str:
    if _FONT_CSS_PATH.is_file():
        return _FONT_CSS_PATH.read_text(encoding="utf-8")
    return ""


def scales_icon_data_uri() -> str:
    if not _SCALES_SVG.is_file():
        return ""
    import base64

    raw = _SCALES_SVG.read_bytes()
    return "data:image/svg+xml;base64," + base64.b64encode(raw).decode("ascii")


VERITAXON_CSS = """
<style>
:root {
  color-scheme: dark;
  /* High-contrast charcoal desk — gold is accent only, never body text */
  --bg: #0e0f0c;
  --bg-shell: #171914;
  --bg-elevated: #22241d;
  --bg-soft: #2b2d25;
  --bg-deep: #0a0b08;
  --border: #3a3c33;
  --border-strong: #525449;
  --text: #fafaf7;
  --text-secondary: #dddcd3;
  --text-muted: #b0afa4;
  --accent: #e0c48a;
  --accent-ink: #1a160e;
  --accent-soft: rgba(224, 196, 138, 0.16);
  --gold: var(--accent);
  --gold-dim: #c4aa72;
  --gold-soft: var(--accent-soft);
  --danger: #ff8e8e;
  --danger-soft: rgba(255, 142, 142, 0.16);
  --ok: #9fd4a3;
  --ok-soft: rgba(159, 212, 163, 0.14);
  --radius: 8px;
  --radius-lg: 12px;
  --font-display: 'Source Serif 4', 'Iowan Old Style', 'Palatino Linotype', Georgia, serif;
  --font-ui: 'IBM Plex Sans', 'Segoe UI', 'Helvetica Neue', sans-serif;
  --font-mono: 'IBM Plex Mono', 'SF Mono', Consolas, monospace;
  --rail: 310px;
  --gutter: 1.35rem;
  --shell-pad: 1rem;
}

html, body, [data-testid="stAppViewContainer"], .stApp,
[data-testid="stAppViewBlockContainer"] {
  background: var(--bg) !important;
  color: var(--text) !important;
  font-family: var(--font-ui) !important;
  font-size: 15.5px !important;
  line-height: 1.55 !important;
  -webkit-font-smoothing: antialiased;
}

[data-testid="stHeader"],
[data-testid="stToolbar"],
[data-testid="stDecoration"],
#MainMenu,
footer,
[data-testid="stStatusWidget"],
div[data-testid="stSidebarCollapsedControl"],
section[data-testid="stSidebar"],
.stAppDeployButton,
.stAppToolbar,
[data-testid="stBreadcrumbs"],
a[href^="#"],
[data-testid="stHeaderActionElements"] {
  display: none !important;
}

.block-container {
  padding: var(--shell-pad) !important;
  max-width: 100% !important;
  margin: 0 !important;
  box-sizing: border-box !important;
}

/* Continuous app shell — avoid unclosed wrapper divs (Streamlit isolates them) */
.vtx-shell-top {
  border: 1px solid var(--border-strong);
  border-bottom: none;
  border-radius: var(--radius-lg) var(--radius-lg) 0 0;
  background: var(--bg-shell);
}

.vtx-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
  min-height: 56px;
  padding: 0.75rem 1.15rem;
  border-bottom: 1px solid var(--border);
}

.vtx-brand {
  display: flex;
  align-items: center;
  gap: 0.7rem;
  min-width: 0;
}

.vtx-brand-mark {
  width: 28px;
  height: 28px;
  flex-shrink: 0;
  display: block;
}

.vtx-brand-name {
  font-family: var(--font-display) !important;
  font-size: 1.35rem !important;
  font-weight: 600 !important;
  letter-spacing: -0.01em;
  color: var(--text) !important;
  margin: 0 !important;
  line-height: 1.1 !important;
}

.vtx-header-meta {
  display: flex;
  align-items: center;
  gap: 0.65rem;
  flex-wrap: wrap;
  justify-content: flex-end;
}

.vtx-case-label {
  font-size: 0.9rem !important;
  color: var(--text-secondary) !important;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 28rem;
}

.vtx-case-label strong {
  color: var(--text) !important;
  font-weight: 600 !important;
}

.vtx-pill {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  padding: 0.28rem 0.65rem;
  border: 1px solid var(--border-strong);
  border-radius: 999px;
  color: var(--text-muted) !important;
  font-size: 0.75rem !important;
  background: var(--bg-deep);
  flex-shrink: 0;
}

.vtx-pill svg {
  width: 11px;
  height: 11px;
  stroke: currentColor;
  fill: none;
}

/* Nav sits in same shell */
[data-testid="stHorizontalBlock"]:has(.vtx-nav-flag) {
  gap: 0 !important;
  margin: 0 !important;
  padding: 0 0.65rem !important;
  border-left: 1px solid var(--border-strong) !important;
  border-right: 1px solid var(--border-strong) !important;
  border-bottom: 1px solid var(--border-strong) !important;
  background: var(--bg-shell) !important;
  align-items: stretch !important;
}

[data-testid="stHorizontalBlock"]:has(.vtx-nav-flag) > div {
  padding: 0 !important;
  flex: 0 1 auto !important;
  width: auto !important;
  max-width: none !important;
}

[data-testid="stHorizontalBlock"]:has(.vtx-nav-flag) .stButton > button {
  width: auto !important;
  min-width: 7.5rem !important;
  background: transparent !important;
  border: none !important;
  border-bottom: 3px solid transparent !important;
  border-radius: 0 !important;
  color: var(--text-muted) !important;
  font-size: 0.95rem !important;
  font-weight: 500 !important;
  padding: 0.75rem 1rem !important;
  box-shadow: none !important;
}

[data-testid="stHorizontalBlock"]:has(.vtx-nav-flag) .stButton > button:hover {
  color: var(--text) !important;
}

/* Active tab: bright white label + accent underline (not gold text) */
[data-testid="stHorizontalBlock"]:has(.vtx-nav-flag) .stButton > button[kind="primary"],
[data-testid="stHorizontalBlock"]:has(.vtx-nav-flag) .stButton > button[data-testid="baseButton-primary"] {
  color: var(--text) !important;
  border-bottom-color: var(--accent) !important;
  background: transparent !important;
  font-weight: 700 !important;
}

/* Persistent case switcher in the nav row */
[data-testid="stHorizontalBlock"]:has(.vtx-nav-flag) > div:has(.vtx-case-switch-flag) {
  margin-left: auto !important;
  min-width: 14rem !important;
  max-width: 22rem !important;
  padding: 0.35rem 0.35rem 0.35rem 0.75rem !important;
  display: flex !important;
  align-items: center !important;
}

[data-testid="stHorizontalBlock"]:has(.vtx-nav-flag) > div:has(.vtx-case-switch-flag) .stSelectbox {
  width: 100% !important;
}

[data-testid="stHorizontalBlock"]:has(.vtx-nav-flag) > div:has(.vtx-case-switch-flag) div[data-baseweb="select"] > div {
  background: var(--bg-deep) !important;
  border: 1px solid var(--border-strong) !important;
  min-height: 2.35rem !important;
}

[data-testid="stHorizontalBlock"]:has(.vtx-nav-flag) > div:last-child {
  padding: 0.35rem 0.65rem 0.35rem 0.15rem !important;
  display: flex !important;
  align-items: center !important;
}

[data-testid="stHorizontalBlock"]:has(.vtx-nav-flag) > div:last-child .stButton > button {
  min-width: 0 !important;
  width: 100% !important;
  border: 1px solid var(--border-strong) !important;
  border-radius: 8px !important;
  border-bottom: 1px solid var(--border-strong) !important;
  background: var(--bg-deep) !important;
  color: var(--text) !important;
  font-size: 0.82rem !important;
  font-weight: 600 !important;
  padding: 0.45rem 0.55rem !important;
}

[data-testid="stHorizontalBlock"]:has(.vtx-nav-flag) > div:last-child .stButton > button:hover {
  border-color: var(--accent) !important;
  color: var(--text) !important;
}

.vtx-active-case-name {
  margin: 0.35rem 0 0.15rem !important;
  font-family: var(--font-display) !important;
  font-size: 1.15rem !important;
  font-weight: 650 !important;
  color: var(--text) !important;
  line-height: 1.25 !important;
}

/* Compact page header — no wrapper div around widgets (Streamlit isolates open HTML) */
.vtx-page-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 1rem;
  margin: 0.35rem 0 1.15rem;
  padding: 0.85rem 0.15rem 0.85rem;
  border-bottom: 1px solid var(--border);
}

.vtx-page-head-main {
  min-width: 0;
}

.vtx-page-kicker {
  margin: 0 0 0.25rem !important;
  font-size: 0.75rem !important;
  font-weight: 700 !important;
  letter-spacing: 0.1em !important;
  text-transform: uppercase !important;
  color: var(--text-muted) !important;
}

.vtx-page-title {
  margin: 0 0 0.35rem !important;
  font-family: var(--font-display) !important;
  font-size: 1.55rem !important;
  font-weight: 650 !important;
  letter-spacing: -0.02em !important;
  color: var(--text) !important;
  line-height: 1.15 !important;
}

.vtx-page-desc {
  margin: 0 !important;
  font-size: 0.98rem !important;
  line-height: 1.5 !important;
  color: var(--text-secondary) !important;
  max-width: 46rem;
}

.vtx-page-aside {
  color: var(--text-secondary) !important;
  font-size: 0.88rem !important;
  font-weight: 550 !important;
  text-align: right;
  white-space: nowrap;
}

/* Split layouts */
[data-testid="stHorizontalBlock"]:has(.vtx-rail) {
  align-items: flex-start !important;
  gap: var(--gutter) !important;
  margin: 0 !important;
}

[data-testid="stHorizontalBlock"]:has(.vtx-rail) > div:first-child {
  flex: 0 0 var(--rail) !important;
  width: var(--rail) !important;
  max-width: var(--rail) !important;
  min-width: 260px !important;
  background: var(--bg-elevated) !important;
  border: 1px solid var(--border-strong) !important;
  border-radius: var(--radius-lg) !important;
  padding: 0.95rem 0.95rem 1.05rem !important;
  box-sizing: border-box !important;
}

[data-testid="stHorizontalBlock"]:has(.vtx-rail) > div:last-child {
  flex: 1 1 auto !important;
  min-width: 0 !important;
  border-left: none !important;
  padding-left: 0.35rem !important;
}

[data-testid="stHorizontalBlock"]:has(.vtx-rail) [data-testid="stHorizontalBlock"] {
  gap: 0.5rem !important;
  border: none !important;
  margin: 0 !important;
}

[data-testid="stHorizontalBlock"]:has(.vtx-rail) [data-testid="stHorizontalBlock"] > div {
  flex: 1 1 auto !important;
  width: auto !important;
  max-width: none !important;
  min-width: 0 !important;
  border: none !important;
  margin: 0 !important;
  padding: 0 !important;
}

.vtx-rail-inner {
  position: sticky;
  top: 0.5rem;
}

.vtx-section-label {
  margin: 0.95rem 0 0.4rem !important;
  font-size: 0.78rem !important;
  font-weight: 700 !important;
  letter-spacing: 0.06em !important;
  text-transform: uppercase !important;
  color: var(--text) !important;
}

.vtx-section-label:first-child {
  margin-top: 0 !important;
}

.vtx-hint {
  margin: 0 0 0.65rem !important;
  font-size: 0.88rem !important;
  line-height: 1.45 !important;
  color: var(--text-secondary) !important;
}

.vtx-status {
  margin: 0 0 0.85rem !important;
  padding: 0.55rem 0.7rem;
  border-radius: var(--radius);
  border: 1px solid var(--border-strong);
  background: var(--bg-deep);
  font-size: 0.88rem !important;
  line-height: 1.45 !important;
  color: var(--text) !important;
}

.vtx-status.ok {
  border-color: rgba(159, 212, 163, 0.45);
  background: var(--ok-soft);
  color: var(--ok) !important;
}

.vtx-status.err {
  border-color: rgba(255, 142, 142, 0.45);
  background: var(--danger-soft);
  color: var(--danger) !important;
}

.vtx-panel {
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--bg-elevated);
  padding: 0.95rem 1rem 1.05rem;
  margin-bottom: 0.85rem;
}

.vtx-panel-title {
  margin: 0 0 0.2rem !important;
  font-size: 0.98rem !important;
  font-weight: 600 !important;
  color: var(--text) !important;
}

.vtx-panel-sub {
  margin: 0 0 0.75rem !important;
  font-size: 0.84rem !important;
  line-height: 1.4 !important;
  color: var(--text-muted) !important;
}

.vtx-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem;
  margin: 0 0 0.85rem;
}

.vtx-chip {
  display: inline-flex;
  align-items: baseline;
  gap: 0.3rem;
  padding: 0.32rem 0.6rem;
  border-radius: 999px;
  border: 1px solid var(--border-strong);
  background: var(--bg-elevated);
  color: var(--text-secondary) !important;
  font-size: 0.82rem !important;
  line-height: 1.2;
}

.vtx-chip strong {
  color: var(--text) !important;
  font-weight: 700 !important;
  font-variant-numeric: tabular-nums;
}

.vtx-heading {
  margin: 1.35rem 0 0.75rem !important;
  font-size: 1.08rem !important;
  font-weight: 700 !important;
  color: var(--text) !important;
  padding-bottom: 0.4rem;
  border-bottom: 1px solid var(--border-strong);
}

.vtx-heading:first-child {
  margin-top: 0.15rem !important;
}

.vtx-empty {
  margin: 0.5rem 0 0;
  padding: 2.25rem 1.5rem;
  border: 1px dashed var(--border-strong);
  border-radius: var(--radius);
  background: var(--bg-elevated);
  text-align: center;
}

.vtx-empty img {
  width: 36px;
  height: 36px;
  margin: 0 auto 0.85rem;
  display: block;
  opacity: 0.9;
}

.vtx-empty h3 {
  margin: 0 0 0.4rem !important;
  font-family: var(--font-display) !important;
  font-size: 1.2rem !important;
  font-weight: 600 !important;
  color: var(--text) !important;
}

.vtx-empty p {
  margin: 0 auto !important;
  max-width: 36ch;
  font-size: 0.9rem !important;
  line-height: 1.5 !important;
  color: var(--text-secondary) !important;
}

.vtx-card {
  padding: 1rem 1.05rem;
  border: 1px solid var(--border-strong);
  border-radius: var(--radius);
  background: var(--bg-elevated);
  margin-bottom: 0.7rem;
}

.vtx-card h3 {
  margin: 0.35rem 0 0.4rem !important;
  font-size: 1.02rem !important;
  font-weight: 650 !important;
  color: var(--text) !important;
  line-height: 1.45 !important;
}

.vtx-card.placeholder {
  border-style: dashed;
  background: transparent;
  text-align: center;
  padding: 1.75rem 1.25rem;
}

.vtx-meta {
  font-size: 0.84rem !important;
  color: var(--text-secondary) !important;
  line-height: 1.45 !important;
}

.vtx-doc {
  display: flex;
  align-items: flex-start;
  gap: 0.65rem;
  padding: 0.7rem 0.75rem;
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--bg-elevated);
  margin-bottom: 0.45rem;
}

.vtx-doc-icon {
  flex-shrink: 0;
  width: 32px;
  height: 32px;
  border-radius: 6px;
  display: grid;
  place-items: center;
  border: 1px solid var(--border);
  background: var(--bg-deep);
  font-size: 0.62rem;
  font-weight: 700;
  color: var(--text-muted);
}

.vtx-doc-name {
  font-size: 0.9rem;
  font-weight: 550;
  color: var(--text) !important;
  line-height: 1.3;
}

.vtx-badge {
  display: inline-block;
  font-size: 0.68rem;
  font-weight: 650;
  letter-spacing: 0.03em;
  text-transform: uppercase;
  padding: 0.18rem 0.45rem;
  border-radius: 999px;
}

.vtx-badge.verified { background: var(--accent-soft); color: var(--text); border: 1px solid rgba(224,196,138,0.45); }
.vtx-badge.unverified { background: var(--danger-soft); color: #ffd0d0; border: 1px solid rgba(255,142,142,0.4); }
.vtx-badge.inference { background: var(--bg-soft); color: var(--text-secondary); border: 1px solid var(--border-strong); }

.vtx-excerpt {
  margin-top: 0.55rem;
  padding: 0.6rem 0.7rem;
  background: var(--bg-deep);
  border: 1px solid var(--border-strong);
  border-radius: 6px;
  font-family: var(--font-mono);
  font-size: 0.84rem;
  line-height: 1.5;
  color: var(--text) !important;
  white-space: pre-wrap;
  user-select: text;
}

.vtx-finding.verified { border-color: rgba(224,196,138,0.55); box-shadow: inset 4px 0 0 var(--accent); }
.vtx-finding.unverified { border-color: rgba(255,142,142,0.5); box-shadow: inset 4px 0 0 var(--danger); }
.vtx-finding.inference { border-color: var(--border-strong); box-shadow: inset 4px 0 0 #8a887c; }

.vtx-viewer {
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--bg-deep);
  overflow: hidden;
  min-height: 360px;
  margin-top: 0.75rem;
}

.vtx-viewer pre {
  margin: 0;
  padding: 1rem;
  white-space: pre-wrap;
  word-break: break-word;
  font-family: var(--font-mono);
  font-size: 0.84rem;
  line-height: 1.55;
  color: var(--text-secondary) !important;
  user-select: text;
}

/* Streamlit controls */
.stTextInput input, .stTextArea textarea,
.stSelectbox div[data-baseweb="select"] > div,
.stMultiSelect div[data-baseweb="select"] > div {
  background: var(--bg-deep) !important;
  border: 1px solid var(--border-strong) !important;
  color: var(--text) !important;
  border-radius: 6px !important;
  font-family: var(--font-ui) !important;
  font-size: 0.95rem !important;
  min-height: 2.5rem !important;
}

[data-testid="stWidgetLabel"] p {
  font-size: 0.9rem !important;
  font-weight: 600 !important;
  color: var(--text) !important;
  margin-bottom: 0.28rem !important;
}

.stButton > button {
  background: var(--bg-soft) !important;
  border: 1px solid var(--border-strong) !important;
  color: var(--text) !important;
  border-radius: 6px !important;
  font-family: var(--font-ui) !important;
  font-size: 0.92rem !important;
  font-weight: 600 !important;
  padding: 0.5rem 0.85rem !important;
  min-height: 2.5rem !important;
}

.stMultiSelect span[data-baseweb="tag"] {
  background: var(--accent-soft) !important;
  color: var(--text) !important;
  border: 1px solid rgba(224,196,138,0.35) !important;
  border-radius: 999px !important;
}

/* Primary actions only — accent fill with dark ink (high contrast) */
.stButton > button[kind="primary"],
.stButton > button[data-testid="baseButton-primary"] {
  background: var(--accent) !important;
  border-color: transparent !important;
  color: var(--accent-ink) !important;
  font-weight: 700 !important;
}

.stButton > button[kind="primary"]:hover,
.stButton > button[data-testid="baseButton-primary"]:hover {
  filter: brightness(1.06);
}

[data-testid="stFileUploader"] {
  background: var(--bg-elevated);
  border: 1px dashed var(--border-strong);
  border-radius: var(--radius);
  padding: 0.55rem;
}

[data-testid="stFileUploader"] section {
  border-color: transparent !important;
  background: var(--bg-deep) !important;
}

/* Do NOT force all markdown to muted secondary — that flattens hierarchy */
.stMarkdown, .stMarkdown p, label {
  font-family: var(--font-ui) !important;
}

.stMarkdown p {
  color: var(--text) !important;
}

div[data-testid="stExpander"] {
  background: var(--bg-elevated) !important;
  border: 1px solid var(--border-strong) !important;
  border-radius: var(--radius) !important;
}

div[data-testid="stExpander"] summary {
  color: var(--text) !important;
  font-weight: 600 !important;
}

.stCaption, [data-testid="stCaptionContainer"],
.stCaption p, [data-testid="stCaptionContainer"] p {
  color: var(--text-secondary) !important;
  font-size: 0.86rem !important;
}

/* Re-assert nav tabs after general primary-button styles */
[data-testid="stHorizontalBlock"]:has(.vtx-nav-flag) .stButton > button[kind="primary"],
[data-testid="stHorizontalBlock"]:has(.vtx-nav-flag) .stButton > button[data-testid="baseButton-primary"] {
  background: transparent !important;
  border: none !important;
  border-bottom: 3px solid var(--accent) !important;
  border-radius: 0 !important;
  color: var(--text) !important;
  box-shadow: none !important;
}

/* Chat workspace */
.vtx-chat-shell {
  display: flex;
  flex-direction: column;
  gap: 0.75rem;
}

.vtx-chat-note {
  margin: 0 0 0.75rem !important;
  padding: 0.65rem 0.8rem;
  border: 1px solid var(--border-strong);
  border-radius: var(--radius);
  background: var(--bg-elevated);
  color: var(--text-secondary) !important;
  font-size: 0.9rem !important;
  line-height: 1.45 !important;
}

[data-testid="stChatMessage"] {
  background: var(--bg-elevated) !important;
  border: 1px solid var(--border-strong) !important;
  border-radius: var(--radius) !important;
  padding: 0.65rem 0.85rem !important;
  margin-bottom: 0.55rem !important;
}

[data-testid="stChatMessage"] p {
  color: var(--text) !important;
  font-size: 0.98rem !important;
  line-height: 1.5 !important;
}

[data-testid="stChatInput"] textarea,
[data-testid="stChatInput"] input {
  color: var(--text) !important;
  background: var(--bg-deep) !important;
}

.vtx-suggest {
  display: flex;
  flex-wrap: wrap;
  gap: 0.45rem;
  margin: 0.35rem 0 0.85rem;
}

.vtx-suggest-item {
  display: inline-block;
  padding: 0.4rem 0.7rem;
  border: 1px solid var(--border-strong);
  border-radius: 999px;
  background: var(--bg-elevated);
  color: var(--text-secondary) !important;
  font-size: 0.82rem !important;
}
</style>
"""


def apply_veritaxon_theme() -> None:
    st.markdown(
        f"<style>{_font_face_css()}</style>" + VERITAXON_CSS,
        unsafe_allow_html=True,
    )


def render_app_header(matter_name: str = "Untitled case") -> None:
    # matter_name kept for API compatibility; the live case switcher shows the active case.
    _ = matter_name
    icon = scales_icon_data_uri()
    icon_html = (
        f'<img class="vtx-brand-mark" src="{icon}" alt="" />'
        if icon
        else '<span class="vtx-brand-mark" style="border:1px solid var(--gold);border-radius:4px"></span>'
    )
    st.markdown(
        f"""
        <div class="vtx-shell-top">
          <div class="vtx-header">
            <div class="vtx-brand">
              {icon_html}
              <div class="vtx-brand-name">Veritaxon</div>
            </div>
            <div class="vtx-header-meta">
              <span class="vtx-pill">
                <svg viewBox="0 0 24 24" aria-hidden="true">
                  <rect x="5" y="11" width="14" height="10" rx="2" stroke-width="1.6"/>
                  <path d="M8 11V8a4 4 0 0 1 8 0v3" stroke-width="1.6"/>
                </svg>
                Local only
              </span>
            </div>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_page_intro(
    eyebrow: str,
    title: str,
    help_text: str,
    flow_steps: tuple[str, ...] | list[str] | None = None,
    aside: str | None = None,
) -> None:
    # flow_steps kept for API compatibility but intentionally unused —
    # professional desk prefers a compact header over tutorial chips.
    _ = flow_steps
    aside_html = f'<div class="vtx-page-aside">{aside}</div>' if aside else ""
    st.markdown(
        f"""
        <div class="vtx-page-head">
          <div class="vtx-page-head-main">
            <p class="vtx-page-kicker">{eyebrow}</p>
            <h1 class="vtx-page-title">{title}</h1>
            <p class="vtx-page-desc">{help_text}</p>
          </div>
          {aside_html}
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_empty_desk(message: str | None = None, detail: str | None = None) -> None:
    icon = scales_icon_data_uri()
    title = message or "Nothing here yet"
    copy = detail or (
        "Create a case, import documents, then run Analysis. "
        "Everything stays on this machine."
    )
    img = f'<img src="{icon}" alt="" />' if icon else ""
    st.markdown(
        f"""
        <div class="vtx-empty">
          {img}
          <h3>{title}</h3>
          <p>{copy}</p>
        </div>
        """,
        unsafe_allow_html=True,
    )


def finding_badge_class(
    is_documented_fact: bool, presentation_label: str, epistemic_status: str
) -> str:
    if is_documented_fact:
        return "verified"
    if presentation_label.startswith("Unverified"):
        return "unverified"
    if epistemic_status == "uncertainty":
        return "unverified"
    return "inference"


def file_extension_label(filename: str) -> str:
    suffix = Path(filename).suffix.lower().lstrip(".")
    return (suffix or "FILE").upper()[:4]


def format_bytes(byte_count: int) -> str:
    if byte_count < 1024:
        return f"{byte_count} B"
    if byte_count < 1024 * 1024:
        return f"{byte_count / 1024:.1f} KB"
    return f"{byte_count / (1024 * 1024):.1f} MB"


def format_date(iso: str) -> str:
    from datetime import datetime

    try:
        cleaned = iso.replace("Z", "+00:00")
        value = datetime.fromisoformat(cleaned)
        return f"{value.strftime('%b')} {value.day}, {value.year}"
    except Exception:
        return iso
