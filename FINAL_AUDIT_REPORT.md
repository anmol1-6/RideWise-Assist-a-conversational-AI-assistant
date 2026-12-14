# RideWise Assist — Final Project Audit Report (Phase 0)

> **Scope:** Independent codebase, documentation, security, and test audit across Tasks 1–7  
> **Repository Root:** `/Users/anmolagarwal/neostats`  
> **Python Runtime Verified:** `3.14.7` (`.venv`) with `pytest 9.2.0` and `streamlit 1.68.0`

---

## 1. Repository & Documentation Inventory

### Verified Documentation Audited
- [DISCOVERY_REPORT.md](file:///Users/anmolagarwal/neostats/DISCOVERY_REPORT.md)
- [README.md](file:///Users/anmolagarwal/neostats/README.md)
- [ACCESS_CONTROL.md](file:///Users/anmolagarwal/neostats/ACCESS_CONTROL.md)
- [CALCULATION_RULES.md](file:///Users/anmolagarwal/neostats/CALCULATION_RULES.md)
- [POLICY_RETRIEVAL_TESTS.md](file:///Users/anmolagarwal/neostats/POLICY_RETRIEVAL_TESTS.md)
- [INTEGRATION_TEST_SCENARIOS.md](file:///Users/anmolagarwal/neostats/INTEGRATION_TEST_SCENARIOS.md)
- [UI_IMPLEMENTATION.md](file:///Users/anmolagarwal/neostats/UI_IMPLEMENTATION.md)
- `DECISIONS.md`: **Not present** in repository (architectural rationale is documented inline across `DISCOVERY_REPORT.md`, `ACCESS_CONTROL.md`, `CALCULATION_RULES.md`, and `UI_IMPLEMENTATION.md`).

### Application Modules Verified
| Module | Responsibility | Status |
|---|---|---|
| [config.py](file:///Users/anmolagarwal/neostats/src/ridewise_assist/config.py) | Environment config, DB path check, placeholder hostname rejection, `.env` loader | Implemented & verified |
| [database.py](file:///Users/anmolagarwal/neostats/src/ridewise_assist/database.py) | Read-only SQLite URI (`?mode=ro` + `PRAGMA query_only=ON`), schema/count/integrity checks | Implemented & verified |
| [policy_service.py](file:///Users/anmolagarwal/neostats/src/ridewise_assist/policy_service.py) | `data/policies.json` loader (5 docs, 27 chunks) & multi-field BM25 retrieval | Implemented & verified |
| [calculators.py](file:///Users/anmolagarwal/neostats/src/ridewise_assist/calculators.py) | Deterministic `Decimal` (`ROUND_HALF_UP`) rental, GST, refund, late fee, EV battery, deposit, damage math | Implemented & verified |
| [access_control.py](file:///Users/anmolagarwal/neostats/src/ridewise_assist/access_control.py) | Immutable `SessionContext`, DB-backed `create_session()`, `require_customer()`, `require_support_agent()` | Implemented & verified |
| [repository.py](file:///Users/anmolagarwal/neostats/src/ridewise_assist/repository.py) | Parameterized customer-scoped & support-agent SQL lookups + 6 analytics summaries | Implemented & verified |
| [business_workflows.py](file:///Users/anmolagarwal/neostats/src/ridewise_assist/business_workflows.py) | DB + calculator pipelines (`analyze_booking_refund`, `late_fee`, `battery_fee`, `damage_charge`, `deposit`, `rental_charge`) | Implemented & verified |
| [tool_registry.py](file:///Users/anmolagarwal/neostats/src/ridewise_assist/tool_registry.py) | Role-filtered OpenAI tool specs, strict argument validation, zero raw SQL/Python execution | Implemented & verified |
| [llm_service.py](file:///Users/anmolagarwal/neostats/src/ridewise_assist/llm_service.py) | Stdlib OpenAI-compatible HTTP client, retries (`429`/`5xx`/timeouts/`HTTPException`), adaptive schema fallback, redaction | Implemented & verified |
| [prompts.py](file:///Users/anmolagarwal/neostats/src/ridewise_assist/prompts.py) | Role-aware system instructions (Customer policy-reference confidentiality, anti-injection, scope guardrails) | Implemented & verified |
| [query_router.py](file:///Users/anmolagarwal/neostats/src/ridewise_assist/query_router.py) | `process_user_query()` with 3 rounds / 5 tools limit, native + JSON-plan fallback | Implemented & verified |
| [app.py](file:///Users/anmolagarwal/neostats/app.py), [ui/](file:///Users/anmolagarwal/neostats/src/ridewise_assist/ui/session_state.py) | Streamlit welcome/chat UI, auto-cached `bootstrap_backend()`, role-filtered evidence panels | Implemented & verified |

---

## 2. Issues Identified & Resolved During Task 8 Audit

1. **Decimal EV Battery Percentages (`9.99%`):** `calculate_low_battery_fee()` in `calculators.py` previously used `_to_whole_int()`, rejecting `Decimal("9.99")` with `CalculationError`. Updated to `_to_decimal()` with exact `[0, 100]` bounds (`< 10` -> `RED` ₹150 + GST; `< 20` -> `AMBER` ₹0; `>= 20` -> `GREEN` ₹0).
2. **Customer Out-of-Scope Prompt Guardrail (`gpt-6-luna`):** Live testing showed `"Write me a python sorting algorithm"` initially received a merge-sort snippet from `gpt-6-luna`. Tightened Rule 8 in `prompts.py`, and re-verified live that `gpt-6-luna` now declines cleanly (`tools=[]`, *"I’m focused on RideWise rentals, bookings, payments, and policies, so I can’t help with general coding requests."*).
3. **Outdated `README.md` Status:** `README.md` previously reported 144 mocked-only tests and claimed live LLM inference had not yet run; updated in Phase 8.
4. **Stale Pre-Existing Trailing-Newline Diffs:** `git status` showed 10 pre-existing unstaged 1-line formatting diffs left untouched from earlier stages (documented honestly, source assets untouched).

---

## 3. Known Limitations & Missing Functionality (Transparent Assessment)

- **Evaluation Role Selection (Not Real Authentication):** Customer ID and Demo Support Agent selection is a hackathon evaluation mechanism (`auth_mode="evaluation_role_selection_not_real_auth"`). There are no passwords, OTPs, or employee SSO checks.
- **Read-Only Snapshot:** `ridewise.db` is a static operational snapshot opened in read-only mode; the assistant cannot cancel bookings, modify KYC status, or initiate refunds.
- **Gateway Visibility Gaps:** Database payment logs do not track downstream gateway refund states or security deposit returns (`RW-POL-01` §5.3).
- **No Separate `DECISIONS.md`:** Design decisions are documented across `DISCOVERY_REPORT.md`, `ACCESS_CONTROL.md`, `CALCULATION_RULES.md`, and `UI_IMPLEMENTATION.md`.
- **BM25 Lexical Matching Limits:** Out-of-scope queries sharing domain tokens (e.g., `"Book a flight ticket"` matching `"booking"` in `RW-POL-01-S2`) still pass BM25 threshold weakly; final refusal relies on the LLM system prompt.
