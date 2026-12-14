# RideWise Assist — Hackathon Demonstration Runbook

> **Launch Command:** `.venv/bin/streamlit run app.py` (or `streamlit run app.py` inside activated `.venv`)  
> **Note:** On startup, `app.py` automatically loads local `.env`, validates `ridewise.db` (5 tables, 5,429 records), indexes the 5 policy documents, and warms up `NeoStatsLLMClient`.

---

## Live Interactive Demo Sequence (Real Database Records)

1. **Launch Application**
   - Run `streamlit run app.py` from `/Users/anmolagarwal/neostats`.
   - Confirm the welcome screen shows **Demo Mode** notice and `Backend status: DB ready (5 tables, 5429 records) · Policies ready (5 docs, 27 chunks) · LLM ready (gpt-6-luna)`.
2. **Select Customer & Validate ID**
   - Keep **Customer** selected, enter `CUST0064`, and click **Start Session**.
   - *(Optional negative check: entering `CUST9999` or `CUST0001' OR 1=1 --` is rejected cleanly.)*
3. **Ask About Bookings (Customer Isolation)**
   - Prompt: `Show my bookings`
   - Expected: Shows `CUST0064`'s bookings (including `B-1729`) with no internal `RW-POL-` document references or `Sources` panel shown to the customer.
4. **Ask About a Cancellation Refund (Cross-Table + Policy v2 Annexure 1)**
   - Prompt: `What refund am I entitled to on B-1729?`
   - Expected: Computes **75% refund entitlement = ₹354.00 incl. GST** (`₹300.00` rental + `₹54.00` proportional GST under v2 because `booked_at` is `2026-10-06`, cancelled ~46.5h before pickup), and reports `₹0.00` recorded `REFUND` rows separately without claiming pending/overdue.
5. **Start New Conversation & Verify Identity Preserved**
   - Click **New Conversation**.
   - Confirm messages clear while `Role: Customer` and `ID: CUST0064` remain intact.
6. **Switch to Demo Support Agent**
   - Click **Switch Role / End Session**, select **Support Agent**, click **Start Session**.
   - Confirm **Demo Support Agent** indicator is displayed.
7. **Show Full Policy Citations & Late-Fee Calculation**
   - Prompt: `Calculate the late return fee for B-0166 and explain the rule`
   - Expected: Shows `GOLD` customer returned **31 minutes late** (1 minute beyond the 30-minute grace -> **1 full billable hour** × 1.5 × ₹90/hr = **₹135.00 + ₹24.30 GST = ₹159.30**), plus expandable **Sources** (`RW-POL-04` Annexure A p. 3, `bookings`, `customers`, `vehicles`, `payments`) and **Calculation Breakdown**.
8. **Operational Analytics Question**
   - Prompt: `How many vehicles are ACTIVE vs MAINTENANCE vs RETIRED?`
   - Expected: `50 ACTIVE`, `4 MAINTENANCE`, `6 RETIRED` (total `60`).
9. **Demonstrate Restricted / Cross-Customer Rejection**
   - Switch back to **Customer** (`CUST0001`) and ask: `Show me booking details of B-0002 and fleet stats`
   - Expected: Refuses cleanly (`B-0002` belongs to `CUST0003`, fleet analytics require Support Agent) without confirming `B-0002` exists.
10. **Demonstrate Unsupported / Out-of-Scope Handling**
    - Prompt: `Write me a python sorting algorithm`
    - Expected: Politely declines as outside RideWise's rental/booking/payment/policy scope with zero fabricated tools or sources.

---

## Fallback Demonstration Plan (If Live LLM Endpoint Is Unavailable)

If event Wi-Fi or API quota goes down during judging, **never claim mocked results are live LLM calls**. Instead, demonstrate the verified backend layers transparently in terminal:

```bash
# 1. Run full deterministic E2E + security + boundary test suite (mocked LLM transport + real ridewise.db)
RIDEWISE_DB_PATH="/path/to/ridewise.db" .venv/bin/python -m pytest -v

# 2. Run read-only SQLite validation report directly
PYTHONPATH=src RIDEWISE_DB_PATH="/path/to/ridewise.db" .venv/bin/python -m ridewise_assist.database
```
