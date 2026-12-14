# RideWise Assist

**RideWise Assist** is a hackathon MVP/prototype conversational AI assistant designed to answer questions from RideWise customers and support agents using RideWise's operational SQLite database (`ridewise.db`) and five policy documents.

> **Current Stage:** Task 5 — Database Retrieval Service & Role-Based Access Control.  
> Read-only SQLite validation, policy retrieval, Decimal calculators, session RBAC, and role-scoped retrieval functions are implemented; NeoStats LLM integration, query routing, and chat UI are not yet implemented.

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
│       ├── access_control.py # Immutable role/session context & RBAC checks (evaluation-scoped)
│       ├── calculators.py    # Deterministic Decimal rental, GST, refund, penalty & deposit math
│       ├── config.py         # Environment variable configuration & DB path validation
│       ├── database.py       # Read-only SQLite access, schema/count/integrity checks
│       ├── policy_service.py # Multi-field BM25 policy loader & search engine
│       └── repository.py     # Parameterized role-scoped customer/agent SQL retrieval
├── tests/
│   ├── __init__.py
│   ├── test_access_control.py # Session & role enforcement tests
│   ├── test_calculators.py    # Unit & fixture tests for calculation engine
│   ├── test_database.py       # Unit & read-only integration tests for database layer
│   ├── test_policy_service.py # Policy KB loading, schema, and retrieval tests
│   └── test_repository.py     # Customer isolation, agent analytics, PII & injection tests
├── .env.example              # Placeholder environment variable template (no secrets)
├── .gitignore
├── requirements.txt
├── ACCESS_CONTROL.md         # RBAC permissions, PII protection & query safety spec
├── CALCULATION_RULES.md      # Formulas, rounding, UTC/IST cutoffs & edge-case specs
├── DISCOVERY_REPORT.md       # Requirements, policy KB, DB audit, architecture & test plan
├── POLICY_RETRIEVAL_TESTS.md # 18-query retrieval quality evaluation report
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
- `NEOSTATS_BASE_URL`, `NEOSTATS_API_KEY`, `NEOSTATS_MODEL`: Placeholders reserved for a later stage when integrating the NeoStats-hosted LLM.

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

The following stages are intentionally **not implemented yet** and will be built in subsequent tasks:

- NeoStats-hosted LLM client and tool-calling orchestration
- Natural-language query routing
- Chat UI (session role/`customer_id` selection and conversation reset)

