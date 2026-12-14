# RideWise Assist

**RideWise Assist** is a hackathon MVP/prototype conversational AI assistant for **RideWise Mobility Pvt. Ltd.** (a Bengaluru bike, scooter, and EV two-wheeler rental business). It answers questions from customers and support agents by combining:

- Read-only operational records in SQLite (`ridewise.db`, 5 tables, 5,429 records).
- Five company policy documents (`RW-POL-01` through `RW-POL-05`, including scanned annexures/diagrams) indexed in `data/policies.json`.
- A deterministic `Decimal` financial calculation engine (`ROUND_HALF_UP`).
- Backend-enforced role-based access control (`Customer` vs. `Demo Support Agent`).
- An OpenAI-compatible Chat Completions orchestrator (`gpt-6-luna` / NeoStats-configured endpoint).
- A Streamlit conversational web interface (`app.py`) that automatically bootstraps the backend on startup.

- **Deterministic Business Logic & Verification (`159` automated tests, `9,080` workflow DB sweep):** `pytest` regression suite passes `159/159`, exhaustive sweep over all `1,800` bookings + `80` damage reports passes with `0` exceptions, and live `gpt-6-luna` integration is verified end-to-end.

---

## Architecture & Technology Stack

- **Frontend (`app.py`, `src/ridewise_assist/ui/`):** Minimal Streamlit UI (`streamlit>=1.35.0`) with Demo Mode role selection, automatic cached backend warmup (`bootstrap_backend()`), bounded conversation history (`<= 10` messages), and role-filtered evidence panels (Customers do not see internal `RW-POL-XX` doc IDs, section/page citations, or database `Sources`; Demo Support Agents see full citations and calculation breakdowns).
- **Database Layer (`src/ridewise_assist/database.py`):** Python `sqlite3` standard library opened strictly in read-only URI mode (`?mode=ro`) plus `PRAGMA query_only = ON`, schema/count validation (`customers: 200`, `vehicles: 60`, `bookings: 1800`, `payments: 3289`, `damage_reports: 80`; total `5,429`), and `PRAGMA integrity_check`.
- **Policy Knowledge Base (`data/policies.json`, `data/policy_registry.json`, `src/ridewise_assist/policy_service.py`):** 27 self-contained chunks across 5 PDFs with multi-field BM25 ranking + domain synonym/unit normalization (no external vector DB), preserving the `RW-POL-03` Page 1 prose vs. signed Annexure 1 discrepancy (`92%` Top-1 / `100%` Top-3 doc accuracy across 25 queries).
- **Deterministic Calculation Engine (`src/ridewise_assist/calculators.py`):** Pure Python `decimal.Decimal` calculators for rental charges (min 2h, daily cap), 18% GST, refund entitlement & reconciliation (`booked_at` UTC/IST cutoff `2026-06-30 18:30:00 UTC`), late-return fees (started-hour 1.5x billing + `GOLD` 30-min inclusive grace), EV low-battery penalties (`<10%` `RED` ₹150 + GST vs. `>=10%` `₹0`, including fractional levels like `9.99%`), security deposit eligibility vs. collected `DEPOSIT` rows, and damage claims (`CHARGED` vs. `OPEN`/`DISPUTED`/`WAIVED`).
- **Role-Based Access Control & Scoped SQL (`src/ridewise_assist/access_control.py`, `src/ridewise_assist/repository.py`):** Frozen `SessionContext`, parameterized `?`-bound SQL queries, customer isolation via `session.customer_id`, `total_matching_count` metadata on paginated booking lookups, default phone/email masking, complete suppression of `driving_license_no` and `payments.remarks`, untrusted-data framing on `damage_reports.description`, and 7 Support-Agent-only analytics endpoints (including `get_operational_analytics` for allowlisted multi-dimension groupings across normalized cities, date ranges, and numeric bands across all 5 tables).
- **Business Workflows, Tool Registry & LLM Orchestration (`src/ridewise_assist/business_workflows.py`, `tool_registry.py`, `llm_service.py`, `prompts.py`, `query_router.py`):** Stdlib HTTPS Chat Completions client with retries (`429`, `5xx`, timeouts, `http.client.HTTPException`), automatic schema adaptation (`max_completion_tokens`, default `temperature`, `reasoning_effort='none'`, and empty-`length` retry), credential redaction, deterministic customer-mode stripping of internal policy doc/page fields (`_strip_internal_doc_refs`), bounded tool loop (max 3 rounds / 5 tool calls per turn), and strict JSON action-plan fallback.

---

## Project Structure

```text
.
├── app.py                        # Streamlit entry point (auto-loads .env & starts backend)
├── data/
│   ├── policies.json             # Structured policy chunks (5 PDFs + scanned annexures)
│   └── policy_registry.json      # Document metadata, SHA-256 checksums & chunk counts
├── src/ridewise_assist/
│   ├── access_control.py         # Immutable SessionContext & DB-backed role creation
│   ├── business_workflows.py     # Controlled DB + calculator analysis pipelines
│   ├── calculators.py            # Deterministic Decimal financial & policy math
│   ├── config.py                 # Env/dotenv loading, URL hostname & DB path validation
│   ├── database.py               # Read-only SQLite access & integrity checks
│   ├── llm_service.py            # OpenAI-compatible HTTP client with retries & redaction
│   ├── policy_service.py         # Multi-field BM25 policy search engine
│   ├── prompts.py                # Role-aware system instructions & anti-injection rules
│   ├── query_router.py           # Bounded orchestrator (`process_user_query`)
│   ├── repository.py             # Parameterized customer/agent SQL & analytics lookups
│   ├── tool_registry.py          # Allowlisted role-gated tools (no raw SQL/Python)
│   └── ui/
│       ├── components.py         # Welcome screen, Demo Support Agent & role-gated panels
│       └── session_state.py      # Backend bootstrap, session state & history controller
├── tests/                        # Unit, integration, security, boundary & UI tests
├── .env.example                  # Placeholder env template (real .env stays gitignored)
├── requirements.txt              # `pytest>=8.0.0`, `streamlit>=1.35.0`
├── DISCOVERY_REPORT.md           # Requirements, policy & database discovery
├── ACCESS_CONTROL.md             # RBAC, PII masking & SQL injection design
├── CALCULATION_RULES.md          # Decimal formulas, rounding & UTC/IST boundary specs
├── POLICY_RETRIEVAL_TESTS.md     # Baseline 18-query policy retrieval report
├── INTEGRATION_TEST_SCENARIOS.md # 15 mocked E2E scenarios
├── UI_IMPLEMENTATION.md          # Frontend architecture & Demo Mode security notes
├── FINAL_AUDIT_REPORT.md         # Task 8 Phase 0 project audit
├── FINAL_EVALUATION.md           # Task 8 25-query RAG, live LLM & latency report
├── SECURITY_REVIEW.md            # Task 8 security controls & residual limitations
└── HACKATHON_DEMO.md             # Step-by-step live demo & fallback script
```

---

## Installation & Configuration

1. **Prerequisites:** Python **3.10+** (verified on Python `3.14.7`).
2. **Install dependencies:**
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
3. **Configure `.env` locally (never commit `.env` or API keys):**
   Copy [`.env.example`](file:///Users/anmolagarwal/neostats/.env.example) to `.env` and set:
   - `RIDEWISE_DB_PATH`: Path to the unmodified `ridewise.db`.
   - `NEOSTATS_BASE_URL`: Valid `http(s)://...` OpenAI-compatible base URL (placeholder URLs such as `https://...` are rejected).
   - `NEOSTATS_API_KEY`: Event/OpenAI API key.
   - `NEOSTATS_MODEL`: Model identifier (e.g., `gpt-6-luna`).

---

## Launching the Application

```bash
streamlit run app.py
```
*(Or `.venv/bin/streamlit run app.py` without activating the venv.)*

- `app.py` automatically loads `.env` (`override=True` outside `pytest`), validates SQLite integrity, indexes `data/policies.json`, and warms up `NeoStatsLLMClient`.
- On the welcome screen, choose **Customer** (with a validated `customer_id`, e.g., `CUST0001` or `CUST0064`) or **Support Agent** (**Demo Support Agent**).

---

## Running Database Validation & Tests

```bash
# Read-only SQLite integrity & count report (5 tables, 5,429 records)
PYTHONPATH=src RIDEWISE_DB_PATH="/path/to/ridewise.db" python3 -m ridewise_assist.database

# Complete automated test suite (159 tests: mocked LLM transport + real ridewise.db)
RIDEWISE_DB_PATH="/path/to/ridewise.db" python3 -m pytest -v
```

---

## Documentation Index

- [`DISCOVERY_REPORT.md`](./DISCOVERY_REPORT.md) — Challenge brief discovery, policy rules & database audit
- [`ACCESS_CONTROL.md`](./ACCESS_CONTROL.md) — RBAC permission matrix, PII masking & SQL safety
- [`CALCULATION_RULES.md`](./CALCULATION_RULES.md) — Deterministic Decimal formulas, UTC/IST cutoff & rounding rules
- [`POLICY_RETRIEVAL_TESTS.md`](./POLICY_RETRIEVAL_TESTS.md) — Baseline 18-query BM25 policy retrieval benchmarks
- [`INTEGRATION_TEST_SCENARIOS.md`](./INTEGRATION_TEST_SCENARIOS.md) — 15 mocked end-to-end orchestration scenarios
- [`UI_IMPLEMENTATION.md`](./UI_IMPLEMENTATION.md) — Streamlit architecture, auto-startup & Demo Mode disclosure
- [`FINAL_AUDIT_REPORT.md`](./FINAL_AUDIT_REPORT.md) — Task 8 Phase 0 codebase audit & gap findings
- [`FINAL_EVALUATION.md`](./FINAL_EVALUATION.md) — 25-query RAG metrics, live LLM checks & measured latencies
- [`SECURITY_REVIEW.md`](./SECURITY_REVIEW.md) — Prompt/SQL injection, PII & credential hygiene review
- [`HACKATHON_DEMO.md`](./HACKATHON_DEMO.md) — Reproducible live demo script & offline fallback plan

---

## Known Limitations

- **Demo Mode Role Selection (Not Production Auth):** Role and `customer_id` selection at startup uses `auth_mode="evaluation_role_selection_not_real_auth"` for hackathon evaluation; production deployment requires real customer/employee SSO and backend-issued sessions.
- **Static Read-Only Database:** `ridewise.db` is a read-only snapshot (`?mode=ro`); the assistant cannot create/cancel bookings, issue refunds, or verify payment-gateway deposit returns.
- **Lexical Retrieval Tradeoff:** BM25 does not evaluate calendar inequalities autonomously (handled deterministically by `calculators.py`) and relies on LLM scope guardrails for out-of-scope prompts containing domain words like `"book"`.
