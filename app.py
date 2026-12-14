"""Streamlit entry point for RideWise Assist."""

from __future__ import annotations

import os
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
from ridewise_assist.ui.session_state import bootstrap_backend, init_ui_state  # noqa: E402

_ENV_OVERRIDE = not bool(os.environ.get("PYTEST_CURRENT_TEST"))
load_env_file(override=_ENV_OVERRIDE)


@st.cache_resource(show_spinner="Starting RideWise Assist backend...")
def _start_backend_runtime(
    _db_path_cfg: str,
    _base_url_cfg: str,
    _model_cfg: str,
    _has_api_key: bool,
):
    """Initialize and cache backend services automatically when the UI starts."""
    return bootstrap_backend(load_env=False)


def main() -> None:
    st.set_page_config(
        page_title="RideWise Assist",
        page_icon="🛵",
        layout="centered",
    )
    inject_minimal_styles()
    init_ui_state(st.session_state)

    load_env_file(override=_ENV_OVERRIDE)
    status, llm_client = _start_backend_runtime(
        os.environ.get("RIDEWISE_DB_PATH", ""),
        os.environ.get("NEOSTATS_BASE_URL", ""),
        os.environ.get("NEOSTATS_MODEL", ""),
        bool(os.environ.get("NEOSTATS_API_KEY", "").strip()),
    )
    st.session_state["backend_status"] = status
    st.session_state["backend_llm_client"] = llm_client

    session = st.session_state.get("session_context")
    if session is None:
        render_welcome_screen(st.session_state)
    else:
        render_sidebar(st.session_state, session)
        render_chat_interface(st.session_state, session)


if __name__ == "__main__":
    main()

