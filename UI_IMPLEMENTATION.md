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
  - Welcome screen (`render_welcome_screen`) with explicit **Evaluation Mode** disclosure (clarifying role/`customer_id` selection is not real authentication).
  - Sidebar + header role badges (`Customer` + `ID: CUSTxxxx` or `Support Agent`) and **New Conversation** controls.
  - Expandable **Sources** (`policy` doc/section/page and `database` table/record citations) and **Calculation Breakdown** panels rendering verified backend calculation fields without UI recalculation.

---

## 2. Backend Integration Contract

1. User enters a message in `st.chat_input`.
2. `submit_user_message` retrieves the trusted `SessionContext` from `st.session_state["session_context"]`.
3. Bounded conversation history (`<= 10` prior messages) is passed to:
   ```python
   process_user_query(session, conversation_history, user_message)
   ```
4. Backend executes role-gated tools, policy retrieval, deterministic Decimal calculations, and NeoStats LLM synthesis.
5. UI renders `answer`, expandable `sources`, structured `calculations`, `needs_clarification` notices, and safe user-friendly errors (zero API keys or stack traces).

