# RideWise Assist

**RideWise Assist** is a hackathon MVP/prototype conversational AI assistant designed to answer questions from RideWise customers and support agents using RideWise's operational SQLite database (`ridewise.db`) and five policy documents.

> **Current Stage:** Task 6 — NeoStats LLM Integration & Query Orchestration.  
> Database access, policy retrieval, Decimal calculators, RBAC, role-aware tools, and NeoStats query orchestration are implemented and verified with mocked LLM tests. The Chat UI (Task 7) is not yet implemented, and live NeoStats endpoint calls await event credentials.

---

## Project Structure

```text
.
├── data/
│   ├── policies.json        # Structured policy chunks (5 PDFs + scanned annexures)
│   └── policy_registry.json # Document manifest with SHA-256 checksums & chunk counts
├── src/
│   └── ridewise_assist/
│       ├── __init__.py
│       ├── access_control.py     # Immutable role/session context & RBAC checks (evaluation-scoped)
│       ├── business_workflows.py # Controlled DB-backed financial calculation workflows
│       ├── calculators.py        # Deterministic Decimal rental, GST, refund, penalty & deposit math
│       ├── config.py             # DB & NeoStats LLM env variable configuration
│       ├── database.py           # Read-only SQLite access, schema/count/integrity checks
│       ├── llm_service.py        # NeoStats OpenAI-compatible HTTP client with retries & redaction
│       ├── policy_service.py     # Multi-field BM25 policy loader & search engine
│       ├── prompts.py            # Role-aware system prompt & anti-injection instructions
│       ├── query_router.py       # Bounded tool-calling orchestrator & strict JSON fallback
│       ├── repository.py         # Parameterized role-scoped customer/agent SQL retrieval
│       └── tool_registry.py      # Role-filtered tool schemas & strict argument validation
├── tests/
│   ├── __init__.py
│   ├── test_access_control.py    # Session & role enforcement tests
│   ├── test_business_workflows.py # Composite DB + calculator workflow tests
│   ├── test_calculators.py       # Unit & fixture tests for calculation engine
│   ├── test_database.py          # Unit & read-only integration tests for database layer
│   ├── test_llm_service.py       # Mocked NeoStats client, retry & redaction tests
│   ├── test_policy_service.py    # Policy KB loading, schema, and retrieval tests
│   ├── test_query_router.py      # Mocked orchestration, loop-limit & security tests
│   ├── test_repository.py        # Customer isolation, agent analytics, PII & injection tests
│   └── test_tool_registry.py     # Role-gated tool registration & permission tests
├── .env.example               # Placeholder environment variable template (no secrets)
├── .gitignore
├── requirements.txt
├── ACCESS_CONTROL.md          # RBAC permissions, PII protection & query safety spec
├── CALCULATION_RULES.md       # Formulas, rounding, UTC/IST cutoffs & edge-case specs
├── DISCOVERY_REPORT.md        # Requirements, policy KB, DB audit, architecture & test plan
├── INTEGRATION_TEST_SCENARIOS.md # 15 end-to-end mocked-LLM integration scenarios
├── POLICY_RETRIEVAL_TESTS.md  # 18-query retrieval quality evaluation report
└── README.md
```

---

## Python Requirements

- Python **3.10+** (verified on Python 3.14.7)
- Install test dependencies (no external database or LLM libraries required yet):

```bash
pip install -r requirements.txt
```

---

## Configuration

Copy `.env.example` to `.env` locally (never commit `.env` or API keys) or export `RIDEWISE_DB_PATH` directly in your shell:

```bash
export RIDEWISE_DB_PATH="/path/to/ridewise.db"
```

Environment variables in `.env.example`:

- `RIDEWISE_DB_PATH`: Path to the original unmodified `ridewise.db` file.
- `NEOSTATS_BASE_URL`: Base URL of the NeoStats-hosted OpenAI-compatible endpoint (shared at event start).
- `NEOSTATS_API_KEY`: Event API key (never commit or hardcode).
- `NEOSTATS_MODEL`: NeoStats-hosted model identifier.
- `NEOSTATS_TIMEOUT_SECONDS`, `NEOSTATS_MAX_RETRIES`, `NEOSTATS_MAX_TOKENS`, `NEOSTATS_TOOL_MODE` (`auto` | `native` | `json_plan`): Optional client tuning settings.

---

## LLM Orchestration & Calculation Workflows

- **API Client (`llm_service.py`):** Connects exclusively to `NEOSTATS_BASE_URL` via stdlib HTTPS (`POST /chat/completions` with `Authorization: Bearer ...`), bounded retries on HTTP `429`/5xx/timeouts, credential redaction in errors, and zero fallback to external providers.
- **Business Workflows (`business_workflows.py`) & Tool Registry (`tool_registry.py`):** Connects trusted `repository.py` queries with `calculators.py` across 6 deterministic workflows (refund, late fee, EV battery, damage, deposit, rental) without duplicating logic between customer and agent roles. Exposes customer-only tools (bound strictly to `session.customer_id`) or support-agent tools (targeted lookups + 6 analytics tools, excluding `get_customer_contact_for_agent` and arbitrary SQL).
- **Bounded Orchestrator (`query_router.py`):** Enforces up to 3 tool rounds / 5 total tool calls per turn, supports native OpenAI `tools` with automatic `json_plan` fallback if an endpoint rejects `tools`, strips spoofed `system` turns from history, wraps tool output as `<untrusted_tool_data>`, and preserves retrieved evidence if the LLM fails mid-turn.

---

## Running Database Validation

Run the read-only validation check directly from the repository root:

```bash
PYTHONPATH=src RIDEWISE_DB_PATH="/path/to/ridewise.db" python3 -m ridewise_assist.database
```

This opens `ridewise.db` in SQLite read-only URI mode (`?mode=ro`) with `PRAGMA query_only = ON`, verifies the 5 required tables (`customers`, `vehicles`, `bookings`, `payments`, `damage_reports`), checks row counts (total `5,429`), and runs `PRAGMA integrity_check`.

---

## Executing Tests

Run the automated test suite with `pytest`:

```bash
RIDEWISE_DB_PATH="/path/to/ridewise.db" python3 -m pytest -v
```

- Tests against the real `ridewise.db` are **strictly read-only** (no writes or mutations are ever attempted on the supplied file).
- Write-rejection, corrupt-file, and missing-table tests run against isolated temporary SQLite databases created by `pytest`.

---

## Implementation Status (Not Yet Implemented)

The following stage is intentionally **not implemented yet**:

- Chat UI (Streamlit web interface with role/`customer_id` selector and conversation reset)
- Live NeoStats API verification (awaiting event credentials)

