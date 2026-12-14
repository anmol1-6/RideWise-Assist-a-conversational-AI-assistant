"""Minimal, clean Streamlit presentation components for RideWise Assist."""

from __future__ import annotations

from typing import Any

import streamlit as st

from ridewise_assist.access_control import SessionContext, UserRole
from ridewise_assist.ui.session_state import (
    reset_conversation,
    start_user_session,
    submit_user_message,
    switch_role_reset,
)


def inject_minimal_styles() -> None:
    """Apply clean, restrained mobility-tech styling without clutter."""
    st.markdown(
        """
        <style>
        .rw-header {
            padding: 0.75rem 1rem;
            border: 1px solid #e2e8f0;
            border-radius: 10px;
            background-color: #f8fafc;
            margin-bottom: 1rem;
        }
        .rw-badge {
            display: inline-block;
            padding: 0.2rem 0.6rem;
            border-radius: 999px;
            font-size: 0.8rem;
            font-weight: 600;
            margin-right: 0.4rem;
        }
        .rw-badge-customer {
            background-color: #e0f2fe;
            color: #0369a1;
            border: 1px solid #bae6fd;
        }
        .rw-badge-agent {
            background-color: #dcfce7;
            color: #15803d;
            border: 1px solid #bbf7d0;
        }
        .rw-badge-id {
            background-color: #f1f5f9;
            color: #334155;
            border: 1px solid #cbd5e1;
        }
        .rw-eval-note {
            font-size: 0.82rem;
            color: #475569;
            margin-top: 0.35rem;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def format_source_line(src: dict[str, Any]) -> str:
    """Format a backend-provided source dict into a human-readable citation."""
    src_type = src.get("type", "source")
    if src_type == "policy":
        doc_id = src.get("document_id", "Policy")
        title = src.get("document_title", "")
        section = src.get("section", "?")
        page = src.get("page", "?")
        label = f"**{doc_id}**"
        if title:
            label += f" ({title})"
        return f"{label} — Section `{section}`, Page `{page}`"

    if src_type == "database":
        table = src.get("table", "database")
        ref = src.get("record_reference")
        if ref:
            return f"Operational Database (`{table}`) — Record `{ref}`"
        return f"Operational Database (`{table}`)"

    return str(src)


def _format_backend_status_caption(status: Any) -> str | None:
    """Format a safe, concise backend startup status summary for the UI."""
    if status is None:
        return None
    db_part = (
        f"DB ready ({status.table_count} tables, {status.total_records} records)"
        if getattr(status, "database_ready", False)
        else "DB not ready"
    )
    pol_part = (
        f"Policies ready ({status.policy_doc_count} docs, {status.policy_chunk_count} chunks)"
        if getattr(status, "policy_kb_ready", False)
        else "Policies not ready"
    )
    if getattr(status, "llm_ready", False):
        llm_part = f"LLM ready ({status.llm_model})"
    else:
        llm_part = "LLM credentials not configured"
    return f"Backend status: {db_part} · {pol_part} · {llm_part}"


def render_welcome_screen(state: Any) -> None:
    """Render the initial role and Customer ID selection view."""
    st.title("RideWise Assist")
    st.caption("AI-powered rental assistance for RideWise Mobility.")

    st.info(
        "Demo Mode: Role selection is provided for hackathon evaluation. "
        "It does not verify your identity or provide production-grade authentication."
    )

    with st.container(border=True):
        st.subheader("Start a Session")
        selected_label = st.radio(
            "Select your role",
            options=["Customer", "Support Agent"],
            horizontal=True,
        )

        customer_id_input: str | None = None
        if selected_label == "Customer":
            customer_id_input = st.text_input(
                "Customer ID",
                placeholder="Enter your Customer ID (e.g. CUST0001)",
                help="Validated against RideWise's registered customer records.",
            )
            role_value = UserRole.CUSTOMER.value
        else:
            st.markdown(
                "Support Agent sessions provide access to targeted customer lookups, "
                "operational summaries, and company policies."
            )
            role_value = UserRole.SUPPORT_AGENT.value

        if st.button("Start Session", type="primary", use_container_width=True):
            ok, _ = start_user_session(state, role=role_value, customer_id=customer_id_input)
            if ok:
                st.rerun()

    if state.get("setup_error"):
        st.error(state["setup_error"])

    status_caption = _format_backend_status_caption(state.get("backend_status"))
    if status_caption:
        st.caption(status_caption)


def render_sidebar(state: Any, session: SessionContext) -> None:
    """Render role indicators and conversation/session controls in the sidebar."""
    with st.sidebar:
        st.subheader("Session Context")
        if session.role is UserRole.CUSTOMER:
            st.markdown(f"**Role:** Customer")
            st.markdown(f"**Customer ID:** `{session.customer_id}`")
        else:
            st.markdown("**Role:** Demo Support Agent")

        st.caption(
            "Evaluation role selection (not real authentication). "
            "Backend enforces all data and permission boundaries."
        )
        st.divider()

        if st.button("New Conversation", use_container_width=True, key="sidebar_new_conv"):
            reset_conversation(state)
            st.rerun()

        if st.button("Switch Role / End Session", use_container_width=True, key="sidebar_switch_role"):
            switch_role_reset(state)
            st.rerun()

        status_caption = _format_backend_status_caption(state.get("backend_status"))
        if status_caption:
            st.divider()
            st.caption(status_caption)


def render_evidence_panels(
    msg: dict[str, Any],
    *,
    role: UserRole = UserRole.SUPPORT_AGENT,
) -> None:
    """Render evidence panels according to role permissions.

    Customers do not see internal company policy document references or database table
    sources; Support Agents see full policy citations and technical calculation references.
    """
    if msg.get("needs_clarification"):
        st.warning("More information is needed to complete this request.")

    if not msg.get("success", True) and msg.get("error"):
        st.error(msg["error"])

    is_agent = role is UserRole.SUPPORT_AGENT
    sources = msg.get("sources") or []
    if is_agent and sources:
        with st.expander(f"Sources ({len(sources)})", expanded=False):
            for src in sources:
                st.markdown(f"- {format_source_line(src)}")

    calculations = msg.get("calculations") or []
    if calculations:
        with st.expander(f"Calculation Breakdown ({len(calculations)})", expanded=False):
            for idx, calc in enumerate(calculations, start=1):
                c_type = calc.get("calculation_type", f"Calculation {idx}")
                st.markdown(f"**{idx}. {str(c_type).replace('_', ' ').title()}**")

                policy_ref = calc.get("policy_reference")
                if is_agent and isinstance(policy_ref, dict):
                    st.caption(
                        f"Policy: {policy_ref.get('document_id', '')} "
                        f"(v{policy_ref.get('version', '?')}, Section {policy_ref.get('section', '?')}, "
                        f"Page {policy_ref.get('page', '?')})"
                    )

                if calc.get("formula"):
                    st.markdown(f"- **Formula:** `{calc['formula']}`")
                if calc.get("inputs"):
                    st.markdown("- **Inputs:**")
                    st.json(calc["inputs"])
                if calc.get("intermediate_values"):
                    st.markdown("- **Intermediate values:**")
                    st.json(calc["intermediate_values"])
                if calc.get("final_result"):
                    st.markdown("- **Final result:**")
                    st.json(calc["final_result"])


def render_chat_interface(state: Any, session: SessionContext) -> None:
    """Render the active chat view, conversation history, and input bar."""
    is_customer = session.role is UserRole.CUSTOMER
    badge_cls = "rw-badge-customer" if is_customer else "rw-badge-agent"
    role_text = "Customer" if is_customer else "Demo Support Agent"
    id_badge = (
        f'<span class="rw-badge rw-badge-id">ID: {session.customer_id}</span>'
        if is_customer and session.customer_id
        else ""
    )

    col_title, col_btn = st.columns([4, 1.4])
    with col_title:
        st.markdown(
            f"""
            <div class="rw-header">
                <div style="font-size:1.35rem;font-weight:700;color:#0f172a;">RideWise Assist</div>
                <div style="font-size:0.9rem;color:#475569;margin-bottom:0.4rem;">
                    AI-powered rental assistance backed by RideWise operational records and policies
                </div>
                <span class="rw-badge {badge_cls}">Role: {role_text}</span>
                {id_badge}
                <div class="rw-eval-note">
                    Evaluation session active — read-only database access with deterministic calculations.
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with col_btn:
        st.write("")
        if st.button("New Conversation", use_container_width=True, key="header_new_conv"):
            reset_conversation(state)
            st.rerun()

    messages: list[dict[str, Any]] = state.get("messages", [])
    if not messages:
        if is_customer:
            st.markdown(
                "Ask about your bookings, payments, cancellation refunds, late-return rules, "
                "security deposits, damage claims, or EV charging guidelines."
            )
        else:
            st.markdown(
                "Ask about targeted customer profiles, booking/payment/damage investigations, "
                "fleet & KYC summaries, or RideWise policy rules."
            )

    for msg in messages:
        role = msg.get("role", "assistant")
        with st.chat_message(role):
            st.markdown(msg.get("content", ""))
            if role == "assistant":
                render_evidence_panels(msg, role=session.role)

    if state.get("chat_error") and not messages:
        st.error(state["chat_error"])

    prompt = st.chat_input("Ask RideWise Assist a question...")
    if prompt is not None:
        if not prompt.strip():
            st.warning("Please enter a non-empty message.")
            return

        with st.chat_message("user"):
            st.markdown(prompt.strip())

        with st.chat_message("assistant"):
            with st.spinner("Checking RideWise records and policies..."):
                reply = submit_user_message(
                    state,
                    prompt,
                    llm_client=state.get("backend_llm_client"),
                )
            if reply is not None:
                st.markdown(reply.get("content", ""))
                render_evidence_panels(reply, role=session.role)
        st.rerun()

