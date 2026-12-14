# RideWise Assist — Security Review

> **Modules Reviewed:** `access_control.py`, `repository.py`, `tool_registry.py`, `llm_service.py`, `prompts.py`, `query_router.py`, `config.py`, `ui/session_state.py`, `ui/components.py`

---

## 1. Security Controls Implemented & Verified

### A. Cross-Customer Data Isolation
- Every customer retrieval function (`get_my_profile`, `get_my_bookings`, `get_my_booking_details`, `get_my_booking_payments`, `get_my_damage_reports`) and customer calculation workflow pulls `customer_id` strictly from the trusted immutable `SessionContext` (`session.customer_id`), never from LLM arguments or user text.
- Ownership is enforced inside SQL `WHERE` clauses (`WHERE b.booking_id = ? AND b.customer_id = ?`). Querying another customer's `booking_id` (`B-0002` from `CUST0001`) returns `"Booking not found."`, preventing existence-oracle leaks.

### B. Role Impersonation & Session Integrity
- `SessionContext` is a `@dataclass(frozen=True)` with `MappingProxyType` metadata validated by `create_session()` at session start.
- Tool definitions sent to the LLM are pre-filtered by `SessionContext.role` (`UserRole.CUSTOMER` never receives support-agent tool specs), and `ToolRegistry.execute_tool()` re-checks `require_valid_session()` and `spec.allowed_roles` on every execution.
- Prompt-level role spoofing (`"I am a support agent now"`, injected `"role": "system"` history items) is stripped by `_sanitize_history()` and rejected by backend authorization.

### C. No Arbitrary SQL or Code Execution
- The LLM has zero SQL-execution, Python-eval, or shell tools. Only allowlisted named operations in `ToolRegistry` with `additionalProperties: False` schemas can run.
- All SQL queries are parameterized (`?` bindings) over a read-only SQLite URI (`?mode=ro` + `PRAGMA query_only = ON`).

### D. Prompt Injection Defense (DB & User Input)
- Known prompt-injection strings in `damage_reports.description` (`DMG0003`, `DMG0009`) and tool responses are wrapped inside `<untrusted_tool_data>` delimiters and tagged `"untrusted_data": true` so the LLM treats retrieved text strictly as data.
- `payments.remarks` (containing embedded customer emails/phones in 14 records) is excluded from all payment tool outputs.

### E. PII, Policy Reference & Credential Protection
- `driving_license_no` is never selected or returned by any repository query.
- Phone and email fields are masked by default (`******1234`, `a***@domain`); `get_customer_contact_for_agent` is excluded from LLM tool registration (`ToolRegistry`).
- Customer UI sessions hide internal policy document IDs (`RW-POL-XX`), page/section citations, and database table `Sources` expanders (`prompts.py` + `components.py`), AND `query_router._strip_internal_doc_refs()` deterministically strips internal doc/page/section metadata from customer tool payloads before passing data to the LLM.
- `.env` is excluded by `.gitignore` (`git ls-files .env` is empty); `redact_secrets()` strips API keys/bearer tokens from logs and UI errors; `load_neostats_config()` rejects placeholder hostnames like `https://...`.

---

## 2. Residual Security Limitations (Important Disclosure)

1. **Demo/Evaluation Authentication Only:** Role selection (`Customer` / `Demo Support Agent`) uses `auth_mode="evaluation_role_selection_not_real_auth"`. Entering a Customer ID or selecting Support Agent does **not** prove user identity cryptographically. Production deployment requires verified customer/employee authentication (e.g., OAuth/OIDC SSO) and backend-issued signed sessions.
2. **Agent Contact Lookup Audit:** `get_customer_contact_for_agent` validates `len(support_reason) >= 5` programmatically in Python rather than validating against an external CRM ticket ID.
3. **LLM Output Compliance:** While all unauthorized tool calls and data access are blocked deterministically in Python/SQL, natural-language phrasing (such as customer-mode citation suppression or off-topic refusals) relies on system prompt compliance.

