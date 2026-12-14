# RideWise Assist — UI Implementation & Backend Integration

> **Entry Point:** `app.py`  
> **UI Modules:** `src/ridewise_assist/ui/session_state.py`, `src/ridewise_assist/ui/components.py`  
> **Backend Integration:** `access_control.create_session` & `query_router.process_user_query`

---

## 1. Frontend Architecture

The UI separates presentation (`components.py`) from session/state orchestration (`session_state.py`) and keeps all business logic, SQL queries, RBAC, and calculations strictly inside the existing backend modules:

- **`app.py`**: Configures the Streamlit page, ensures `src/` is importable, initializes `st.session_state`, and switches cleanly between the welcome role-setup screen and the active chat view.
- **`src/ridewise_assist/ui/session_state.py`**:
  - `start_user_session(...)`: Delegates session creation exclusively to `access_control.create_session(role, customer_id)` so Customer IDs are validated against `ridewise.db` before chat begins.
  - `reset_conversation(...)`: Clears `messages` and transient turn errors while preserving the active `SessionContext` (role and `customer_id`).
  - `switch_role_reset(...)`: Clears both `SessionContext` and `messages` to return to role selection.
  - `submit_user_message(...)`: Rejects empty inputs, validates `SessionContext`, constructs a bounded user/assistant history window (`DEFAULT_HISTORY_WINDOW = 10`, matching `query_router.MAX_HISTORY_MESSAGES`), calls `query_router.process_user_query(...)`, and sanitizes errors/secrets.
- **`src/ridewise_assist/ui/components.py`**:
  - Minimal mobility-tech styling (`inject_minimal_styles`).
  - Welcome screen (`render_welcome_screen`) with explicit **Demo Mode** disclosure clarifying that role/`customer_id` selection is for hackathon evaluation and is not production authentication.
  - Sidebar + header role badges (`Customer` + `ID: CUSTxxxx` or `Demo Support Agent`) and **New Conversation** controls.
  - Role-appropriate response rendering: **Support Agents** see expandable **Sources** (`policy` doc/section/page and `database` table/record citations) and full **Calculation Breakdown** policy metadata; **Customers** do not see internal policy document references or database source lists (enforced in both `query_router._strip_internal_doc_refs()` and UI `render_evidence_panels()`), receiving customer-friendly plain-language answers.

---

## 2. Backend Integration Contract

1. On UI startup, `app.py` automatically runs `bootstrap_backend()` (cached via `@st.cache_resource`) to load `.env`, validate read-only SQLite access, index policies, and warm up `NeoStatsLLMClient`.
2. User enters a message in `st.chat_input`.
3. `submit_user_message` retrieves the trusted `SessionContext` from `st.session_state["session_context"]`.
4. Bounded conversation history (`<= 10` prior messages) is passed to:
   ```python
   process_user_query(session, conversation_history, user_message)
   ```
5. Backend executes role-gated tools, policy retrieval, deterministic Decimal calculations, and NeoStats LLM synthesis.
6. UI renders `answer`, role-gated supporting evidence, `needs_clarification` notices, and safe user-friendly errors (zero API keys or stack traces).
7. **Production Requirements:** Production deployment must replace Demo Mode selection with verified customer/employee SSO or identity-provider authentication and server-issued session tokens.

