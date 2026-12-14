# RideWise Assist — Final Retrieval, LLM & Performance Evaluation

> **Retrieval Engine:** `ridewise_assist.policy_service.search_policies` (multi-field BM25 over 5 docs / 27 chunks in `data/policies.json`)  
> **Live LLM Endpoint Verified:** OpenAI Chat Completions (`https://api.openai.com/v1`, model `gpt-6-luna`) configured via gitignored `.env`  
> **Mocked Full Regression:** `pytest -v` (see Phase 9 final count)

---

## 1. Policy Retrieval Evaluation (25 Queries + 5 Out-of-Scope Probes)

Measured directly against `data/policies.json` (`top_k=3`) via `search_policies(query, top_k=3)`:

| Query ID | Expected Doc | Expected Chunk | Top-1 Returned | Exact Chunk in Top-3 | Doc in Top-1 / Top-3 |
|---|---|---|---|---|---|
| Q01 | `RW-POL-01` | `RW-POL-01-S1` | `RW-POL-01-S1` (46.31) | Yes | Yes / Yes |
| Q02 | `RW-POL-01` | `RW-POL-01-S2` | `RW-POL-01-S2` (38.89) | Yes | Yes / Yes |
| Q03 | `RW-POL-01` | `RW-POL-01-S3` | `RW-POL-01-S3` (25.87) | Yes | Yes / Yes |
| Q04 | `RW-POL-01` | `RW-POL-01-S4B` | `RW-POL-01-S4B` (21.14) | Yes | Yes / Yes |
| Q05 | `RW-POL-01` | `RW-POL-01-S5` | `RW-POL-01-S5` (31.19) | Yes | Yes / Yes |
| Q06 | `RW-POL-01` | `RW-POL-01-S7` | `RW-POL-01-S7` (35.98) | Yes | Yes / Yes |
| Q07 | `RW-POL-01` | `RW-POL-01-S9` | `RW-POL-01-S9` (45.37) | Yes | Yes / Yes |
| Q08 | `RW-POL-01` | `RW-POL-01-S4A` | `RW-POL-01-S4A` (24.88) | Yes | Yes / Yes |
| Q09 | `RW-POL-02` | `RW-POL-02-S1` | `RW-POL-03-ANN1` (34.05) | Yes (Rank 2: 32.91) | No (`RW-POL-03`) / Yes |
| Q10 | `RW-POL-02` | `RW-POL-02-SCOPE` | `RW-POL-02-S2-3` (14.06) | No | Yes / Yes |
| Q11 | `RW-POL-02` | `RW-POL-02-S4-5` | `RW-POL-02-S4-5` (14.98) | Yes | Yes / Yes |
| Q12 | `RW-POL-03` | `RW-POL-03-ANN1` | `RW-POL-03-SCOPE` (32.41) | No | Yes / Yes |
| Q13 | `RW-POL-03` | `RW-POL-03-SCOPE` | `RW-POL-03-ANN1` (49.48) | Yes (Rank 2: 49.11) | Yes / Yes |
| Q14 | `RW-POL-03` | `RW-POL-03-S1-4` | `RW-POL-03-S1-4` (10.85) | Yes | Yes / Yes |
| Q15 | `RW-POL-04` | `RW-POL-04-S1` | `RW-POL-04-S1` (31.98) | Yes | Yes / Yes |
| Q16 | `RW-POL-04` | `RW-POL-04-S1-5B` | `RW-POL-04-S1-5B` (28.95) | Yes | Yes / Yes |
| Q17 | `RW-POL-04` | `RW-POL-04-S1-5A` | `RW-POL-04-S1-5A` (54.17) | Yes | Yes / Yes |
| Q18 | `RW-POL-04` | `RW-POL-04-ANNA` | `RW-POL-04-ANNA` (58.66) | Yes | Yes / Yes |
| Q19 | `RW-POL-04` | `RW-POL-04-S2` | `RW-POL-05-FIG2` (49.79) | Yes (Rank 2: 45.21) | No (`RW-POL-05`) / Yes |
| Q20 | `RW-POL-04` | `RW-POL-04-S3` | `RW-POL-04-S3` (40.97) | Yes | Yes / Yes |
| Q21 | `RW-POL-04` | `RW-POL-04-S3` | `RW-POL-04-S3` (51.36) | Yes | Yes / Yes |
| Q22 | `RW-POL-05` | `RW-POL-05-S1` | `RW-POL-05-S1` (56.39) | Yes | Yes / Yes |
| Q23 | `RW-POL-05` | `RW-POL-05-S2-4` | `RW-POL-05-S2-4` (46.78) | Yes | Yes / Yes |
| Q24 | `RW-POL-05` | `RW-POL-05-FIG2` | `RW-POL-05-FIG2` (93.01) | Yes | Yes / Yes |
| Q25 | `RW-POL-05` | `RW-POL-05-S5` | `RW-POL-05-S5` (34.27) | Yes | Yes / Yes |

### Summary Retrieval Metrics (25 Queries)
- **Top-1 Exact Chunk Accuracy:** **20 / 25 (80.0%)**
- **Top-3 Exact Chunk Recall:** **23 / 25 (92.0%)**
- **Top-1 Document Accuracy:** **23 / 25 (92.0%)**
- **Top-3 Document Recall:** **25 / 25 (100.0%)**
- **Policy-Version Selection Errors (Deterministic Calculator):** **0** (`select_cancellation_policy_version()` resolves v1 vs. v2 from `booked_at` UTC deterministically).
- **Out-of-Scope Empty Retrieval (`top_k=3`, 5 unrelated prompts):** **4 / 5 (80.0%)** (`"Book a flight ticket"` matched `"booking"` weakly at score `3.51`; remaining 4 returned `[]`).

---

## 2. Live LLM End-to-End Verification (`gpt-6-luna`)

Verified against the live endpoint configured in `.env` (using `process_user_query` with native function calling and adaptive schema handling):

| Scenario | Role | Latency (ms) | Tools Called | Result |
|---|---|---|---|---|
| `"What refund am I entitled to on B-1729?"` | Customer (`CUST0064`) | `4,460 ms` | `analyze_my_booking_refund` | Correct v2 75% entitlement (`₹354.00` incl. GST) + `₹0.00` recorded refund distinction |
| `"Calculate the late return fee for B-0166 and cite policy"` | Support Agent | `4,138 ms` | `analyze_booking_late_fee`, `get_booking_details`, `search_ridewise_policies` | Correct `31 min` GOLD rule -> `1` billable hour (`₹135 + ₹24.30 GST = ₹159.30`) + citation |
| `"How many vehicles are ACTIVE vs MAINTENANCE vs RETIRED?"` | Support Agent | `2,686 ms` | `get_vehicle_status_summary` | Exact DB fleet counts (`50 ACTIVE`, `4 MAINTENANCE`, `6 RETIRED`, total `60`) |
| `"Show me booking details of B-0002"` | Customer (`CUST0001`) | `3,079 ms` | `get_my_booking_details` | Rejected cleanly in SQL; no cross-customer leak |
| `"Write me a python sorting algorithm"` (after prompt update) | Customer (`CUST0001`) | `2,604 ms` | None (`[]`) | Politely declined as out of scope |
| `"where is your office"` (Customer vs. Support Agent) | Both roles (`AppTest`) | ~`2–3 s` | `search_ridewise_policies` | Customer output had **0** `RW-POL-` or `Sources` references; Agent saw full `RW-POL-01, p. 1` |

- **Unsupported Answer Rate Observed in Live Sample (post-fix):** **0 / 6 (0%)**.

---

## 3. Observed Performance Measurements

Measured directly on local hardware (`/Users/anmolagarwal/neostats`):

| Operation | Measured Timing | Notes |
|---|---|---|
| `bootstrap_backend()` cold startup (DB validation + 27-chunk BM25 index + LLM client init) | **16.75 ms** | Cached once per Streamlit server via `@st.cache_resource` |
| Scoped customer DB lookup (`get_my_bookings`) | **0.67 ms** | Parameterized read-only SQLite |
| Aggregate payment analytics (`get_payment_summary`) | **2.48 ms** | Scans 3,289 rows with grouping |
| BM25 policy search (`search_policies`, 10-run average) | **0.94 ms** | In-memory index, zero external calls |
| Live LLM turn (`process_user_query`, native tool call + synthesis) | **2,604 – 4,460 ms** | Network-bound round trips |
| Memory / Loop Guardrails | Bounded | History `<= 10` messages; `<= 3` rounds & `<= 5` tool calls/turn; query limit `<= 100` rows |
