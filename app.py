"""Streamlit entry point for RideWise Assist."""

from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from ridewise_assist.config import load_env_file  # noqa: E402
from ridewise_assist.ui.components import (  # noqa: E402
    inject_minimal_styles,
    render_chat_interface,
    render_sidebar,
    render_welcome_screen,
)
from ridewise_assist.ui.session_state import init_ui_state  # noqa: E402

load_env_file()


def main() -> None:
    st.set_page_config(
        page_title="RideWise Assist",
        page_icon="🛵",
        layout="centered",
    )
    inject_minimal_styles()
    init_ui_state(st.session_state)

    session = st.session_state.get("session_context")
    if session is None:
        render_welcome_screen(st.session_state)
    else:
        render_sidebar(st.session_state, session)
        render_chat_interface(st.session_state, session)


if __name__ == "__main__":
    main()

