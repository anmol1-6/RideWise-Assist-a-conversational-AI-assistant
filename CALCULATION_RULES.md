# RideWise Assist — Deterministic Calculation Rules

> **Module:** `src/ridewise_assist/calculators.py`  
> **Arithmetic Standard:** Python `decimal.Decimal` with 2-decimal precision (`Decimal("0.01")`) and `ROUND_HALF_UP`  
> **Policy Basis:** `RW-POL-01` through `RW-POL-05` + `data_dictionary.md`

---

## 1. Global Financial & Timestamp Conventions

### Rounding Convention (Implementation Standard vs. Policy)
- **Implementation Assumption:** All monetary amounts are quantized to `Decimal("0.01")` using `ROUND_HALF_UP`. Intermediate arithmetic (e.g., `lead_time_hours`, `lateness_minutes`) retains higher precision and only final currency amounts are rounded to 2 decimal places.
- **Observed DB Variance Note:** Policy documents do not explicitly state a half-paisa tie-breaking mode. Inspection of `ridewise.db` (`payments`) shows 3 refund rows (`PAY02479`, `PAY02613` at `-41.25 × 0.18 = -7.425 → -7.42`, and `PAY03125` at `29.70 × 0.75 = 22.275 → -22.27`) that reflect binary float / half-even rounding in the legacy dataset. Using `Decimal` + `ROUND_HALF_UP` may differ by ₹0.01 on half-paisa boundary cases, which `reconcile_refund()` surfaces transparently rather than masking.

### Timezone Handling
- **Policy Rule:** Cutoff dates (`1 July 2026, 00:00 IST`) and support hours are specified in **IST (`UTC+05:30`)**.
- **Database Rule (`data_dictionary.md`):** All SQLite timestamps are stored in **UTC** (`YYYY-MM-DD HH:MM:SS`).
- **Implementation:** `parse_utc_timestamp()` treats naive strings/datetimes as UTC and converts timezone-aware inputs to UTC via `.astimezone(timezone.utc)`. The v2 policy cutoff is fixed as `2026-06-30 18:30:00 UTC` (`2026-07-01 00:00:00 IST`).

---

## 2. GST Calculator (`calculate_gst`)

- **Policy Source:** `RW-POL-01` §4.3 & §5.2 (p. 2); `RW-POL-04` header (p. 1).
- **Exact Formula:**
  - `taxable_amount = round_money(amount)`
  - `gst_amount = round_money(taxable_amount × rate)` (default `rate = 0.18`)
  - `gross_total = taxable_amount + gst_amount`
- **Inputs:** `amount` (non-negative pre-GST amount), `rate` (default `Decimal("0.18")`, range `0..1`).
- **Outputs:** `GstBreakdown` (`taxable_amount`, `gst_rate`, `gst_percentage`, `gst_amount`, `gross_total`, `rounding_convention`, `policy_rule`).
- **Boundary Conditions:** `amount == 0` yields `gst_amount = 0.00`; security deposits are **exempt** (0% GST).
- **Missing/Invalid Data:** Raises `CalculationError` on `None`, `bool`, non-numeric strings, negative amounts, or rates outside `[0, 1]`. Never adds GST twice to an already-gross amount.
- **Example:** `calculate_gst(500)` → `taxable = ₹500.00`, `gst = ₹90.00`, `gross = ₹590.00`.

---

## 3. Rental Charge Calculator (`calculate_rental_charge`)

- **Policy Source:** `RW-POL-01` §3.2 (p. 1) & §4.1–4.3 (pp. 1–2).
- **Exact Formula:**
  - `full_days = duration_hours // 24`
  - `remaining_hours = duration_hours % 24`
  - `daily_component = full_days × daily_rate`
  - `hourly_component = min(remaining_hours × hourly_rate, daily_rate)`
  - `base_rental_charge = daily_component + hourly_component`
  - `gst_amount = calculate_gst(base_rental_charge).gst_amount`
  - `total_amount = base_rental_charge + gst_amount`
- **Inputs:** `duration_hours` (whole `int >= 2`), `hourly_rate` (`> 0`), `daily_rate` (`> 0`).
- **Outputs:** `RentalChargeResult` (duration, blocks, remaining hours, daily & hourly components, `hourly_capped` flag, base charge, GST, gross total, policy rule, explanation).
- **Boundary Conditions:** Minimum `2` whole hours (`duration_hours < 2` rejected). Remaining hours cap at 1 `daily_rate` (e.g., at `₹80/hr`, `₹700/day`, `10h` costs `₹700`, not `₹800`).
- **Missing/Invalid Data:** Raises `CalculationError` for `duration_hours < 2`, fractional hours, booleans, or non-positive rates. Never hardcodes model-specific rates.
- **Examples (`₹80/hr`, `₹700/day`):** `4h → ₹320.00` base (`₹377.60` incl. GST); `10h → ₹700.00` base (capped); `24h → ₹700.00` base; `27h → ₹940.00` base; `48h → ₹1,400.00` base; `50h → ₹1,560.00` base.

---

## 4. Refund Entitlement & Reconciliation (`calculate_refund_entitlement`, `reconcile_refund`)

- **Policy Source:** `RW-POL-02` (v1, p. 1), `RW-POL-03` (v2, p. 1 & scanned Annexure 1, p. 2), `RW-POL-01` §7.2 (p. 2).
- **Version Selection Formula (`select_cancellation_policy_version`):**
  - If `booked_at_utc < 2026-06-30 18:30:00 UTC` (`2026-07-01 00:00:00 IST`) → **v1 (`RW-POL-02`)**
  - If `booked_at_utc >= 2026-06-30 18:30:00 UTC` → **v2 (`RW-POL-03`)**
- **Refund Percentage Rules:**
  - `CNL_S` (Cancelled by RideWise): **100%** regardless of timing.
  - `NSH` (No-show): **0%** (`cancelled_at` must be `None`).
  - `CNL_U` (Cancelled by customer, requires `cancelled_at < scheduled_start`):
    - **v1:** `lead_time >= 24h → 100%`; `6h <= lead_time < 24h → 50%`; `< 6h → 0%`.
    - **v2 (Signed Annexure 1):** `lead_time >= 48h → 100%`; `12h <= lead_time < 48h → 75%`; `2h <= lead_time < 12h → 25%`; `< 2h → 0%`.
- **Amount Formula:**
  - Aggregates **only** `payment_type == 'BOOKING'` and `payment_status == 'SUCCESS'` rows (`paid_ex_gst`, `paid_gst`), excluding `FAILED`, `PENDING`, `DEPOSIT`, `PENALTY`, and `REFUND`.
  - `refund_ex_gst = round_money(paid_ex_gst × (refund_pct / 100))`
  - `proportional_gst_refund = round_money(paid_gst × (refund_pct / 100))`
  - `total_refund_entitlement = refund_ex_gst + proportional_gst_refund`
- **Reconciliation (`reconcile_refund`):**
  - Sums `payment_type == 'REFUND'` and `payment_status == 'SUCCESS'` (stored negative in DB; converted to positive magnitude).
  - `unreconciled_balance = max(0, entitlement_total - actual_refund_total)`
  - `excess_refund_amount = max(0, actual_refund_total - entitlement_total)`
- **Known Ambiguities & Constraints:**
  - **v2 Prose Contradiction:** `RW-POL-03` p. 1 prose states *"wider full-refund window"*, contradicting signed Annexure 1 (`>= 48h` vs. v1 `>= 24h`). Signed Annexure 1 takes strict precedence.
  - **Missing Refund Entries:** Unreconciled balances in `payments` do **not** independently prove a refund is pending or overdue, nor do they show gateway-processed security deposit returns (`RW-POL-01` §5.3).
- **Missing/Invalid Data:** Rejects non-cancellation statuses (`CMP`, `ONG`, `UPC`), `CNL_U` without `cancelled_at` or with `cancelled_at >= scheduled_start`, `NSH` with `cancelled_at`, and missing payment amounts/GST.
- **Example:** `CNL_U` booked `2026-10-06 09:00 UTC` (v2), paid `₹120 + ₹280 = ₹400` (`₹72` GST) across 2 instalments, cancelled `46.5h` before pickup → `75%`: `₹300.00` base + `₹54.00` GST = `₹354.00`.

---

## 5. Late Return Fee Calculator (`calculate_late_return_fee`)

- **Policy Source:** `RW-POL-04` §1.1–1.5 (pp. 1–2) & scanned Annexure A (p. 3).
- **Exact Formula:**
  - `delta_seconds = int((actual_return_utc - scheduled_end_utc).total_seconds())`
  - If `delta_seconds <= 0` → `billable_hours = 0`.
  - If `customer_tier == 'GOLD'` and `delta_seconds <= 1800` (30 minutes inclusive) → `billable_hours = 0`.
  - Otherwise: `billable_hours = (delta_seconds + 3599) // 3600` (every started hour from minute 1 counts as 1 full hour; 30m grace is **not** subtracted when exceeded).
  - `base_late_fee = round_money(billable_hours × 1.5 × hourly_rate)`
  - `gross_late_fee = calculate_gst(base_late_fee).gross_total` (18% GST).
- **Inputs:** `scheduled_end`, `actual_return_at`, `hourly_rate (> 0)`, `customer_tier` (`STANDARD`, `SILVER`, `GOLD`).
- **Boundary Conditions:** `GOLD` at exactly `30m 00s` → `₹0.00`; `GOLD` at `30m 01s` → `1` billable hour (`1.5 × hourly_rate + 18% GST`); `STANDARD`/`SILVER` at `1s` late → `1` billable hour.
- **Missing/Invalid Data:** Rejects `None` timestamps (e.g., unreturned vehicles), unknown tiers, or non-positive hourly rates.
- **Example:** `GOLD` returning `45 min` late at `₹90/hr` → `1` hr × `1.5 × ₹90` = `₹135.00` base + `₹24.30` GST = `₹159.30`.

---

## 6. EV Low-Battery Penalty Calculator (`calculate_low_battery_fee`)

- **Policy Source:** `RW-POL-04` §2 (p. 2) & `RW-POL-05` Figure 2 (p. 2).
- **Exact Rule:**
  - Non-EV (`is_ev=False`): Not applicable (`₹0.00`).
  - EV (`is_ev=True`): `0 <= pct < 10` (`RED`) → `₹150.00` base + `₹27.00` GST = `₹177.00`; `10 <= pct <= 19` (`AMBER`) → `₹0.00`; `20 <= pct <= 100` (`GREEN`) → `₹0.00`.
- **Boundary Conditions:** Exactly `10%` incurs **no fee** (`"Exactly 10% is not below 10%"`). Independent of late-return fees.
- **Missing/Invalid Data:** `return_battery_pct=None` for an EV raises `CalculationError` (never defaulted to `0%`); out-of-range (`< 0` or `> 100`) or non-EV with battery % raises `CalculationError`.

---

## 7. Security Deposit Calculator (`calculate_security_deposit`)

- **Policy Source:** `RW-POL-01` §5.1–5.3 (p. 2).
- **Important Policy Distinction:** `RW-POL-01` §5.1 states a refundable security deposit **may** be collected when a booking is made—it is **not** mandatory on every rental (`is_mandatory = False`). The calculator explicitly distinguishes:
  1. **Deposit eligibility (`deposit_eligible`):** Whether the vehicle type and duration qualify under §5.1.
  2. **Potential deposit amount (`potential_deposit_amount`):**
     - `BIKE` / `EV_BIKE` (any rental `>= 2h`): up to `₹1,000.00` (`deposit_eligible = True`)
     - `SCOOTER` / `EV_SCOOTER` (`duration_hours >= 24`): up to `₹500.00` (`deposit_eligible = True`); (`< 24h`): `₹0.00` (`deposit_eligible = False`)
  3. **Actual deposit collected (`actual_deposit_collected`):** Determined **only** from `SUCCESS` `DEPOSIT` payment rows when `payment_rows` are provided (or `None` when payment records are not provided). Policy eligibility must never be misrepresented as an actual payment.
- **GST:** `gst_amount = ₹0.00` (deposits are GST-exempt).
- **Missing/Invalid Data:** Rejects unknown `vehicle_type` or `duration_hours < 2`. Clarifies gateway deposit returns do not appear in RideWise payment records.

---

## 8. Damage Charge Calculator (`calculate_damage_charge`)

- **Policy Source:** `RW-POL-04` §3.1–3.2 (p. 2) & header (p. 1).
- **Exact Rule:**
  - `CHARGED`: Confirmed customer charge = `assessed_cost` + `18% GST`.
  - `OPEN`, `DISPUTED`, `WAIVED`: `is_confirmed_charge = False`, confirmed charge = `₹0.00` (preserving `assessed_cost` as uncharged/under-review/waived).
- **Known Ambiguities:** Policy does not fix a flat rupee fee for `LOST_KEY` (`"cost of replacement"`, `RW-POL-04` §3.2), so `assessed_cost` must always come from the hub assessment in the database.
- **Missing/Invalid Data:** Rejects `assessed_cost=None`, negative costs, or invalid `claim_status`.

---

## 9. Payment Aggregation Helpers (`aggregate_successful_booking_payments`, `aggregate_successful_refunds`, `summarize_payments`)

- **Policy Source:** `RW-POL-01` §4.3–4.4, §5.2–5.3; `data_dictionary.md`.
- **Rules:**
  - Strictly count `payment_status == 'SUCCESS'` rows; exclude `FAILED` and `PENDING` rows from paid/refunded totals while tracking excluded counts.
  - Aggregate multiple `BOOKING` instalments per booking; keep `DEPOSIT` (0% GST), `PENALTY` (18% GST), and negative `REFUND` transactions separated.
  - Never read, expose, or pass free-text `remarks` into calculation outputs.

