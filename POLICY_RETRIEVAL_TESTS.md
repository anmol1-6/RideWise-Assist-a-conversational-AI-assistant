# Policy Retrieval Quality Evaluation

> **Evaluated Engine:** `ridewise_assist.policy_service.search_policies` (multi-field BM25 + lemma/synonym normalization, no external embeddings or LLM)  
> **Knowledge Base:** `data/policies.json` (5 documents, 27 chunks)  
> **Evaluation Date:** 14 December 2026

---

## 1. Evaluation Table (18 Natural-Language Queries)

| # | Natural-Language Query | Expected Source (`Doc / Section / Page`) | Actual Top-3 Results (`chunk_id (page: score)`) | Correct Source Retrieved? | Retrieval Weakness / Observation |
|---|---|---|---|---|---|
| **Q1** | What is the minimum age and driving licence requirement to rent a vehicle? | `RW-POL-01`, §1, p. 1 | 1. `RW-POL-01-S1` (p1: 47.31)<br>2. `RW-POL-01-S2` (p1: 31.10)<br>3. `RW-POL-01-S3` (p1: 8.07) | **Yes (Rank 1)** | Strong separation between eligibility (§1) and KYC (§2). |
| **Q2** | Can a customer with PENDING KYC pick up a scooter they booked? | `RW-POL-01`, §2, p. 1 | 1. `RW-POL-01-S2` (p1: 42.41)<br>2. `RW-POL-02-S2-3` (p1: 9.36)<br>3. `RW-POL-01-S1` (p1: 4.84) | **Yes (Rank 1)** | None; exact KYC rules ranked far above secondary hits. |
| **Q3** | Which hubs does RideWise operate in Bengaluru and can I return to a different hub? | `RW-POL-01`, §3, p. 1 | 1. `RW-POL-01-S3` (p1: 25.87)<br>2. `RW-POL-05-S2-4` (p1: 9.73)<br>3. `RW-POL-04-S3` (p2: 7.69) | **Yes (Rank 1)** | None; all 7 hubs and same-hub rule retrieved at Rank 1. |
| **Q4** | How is rental price calculated when someone books for 10 hours or 27 hours? | `RW-POL-01`, §4.1–4.4, p. 1–2 | 1. `RW-POL-01-S4B` (p2: 21.14)<br>2. `RW-POL-04-S2` (p2: 7.73)<br>3. `RW-POL-05-FIG2` (p2: 7.59) | **Partial (Top 1 has examples, missed S4A formula)** | `S4B` (p. 2) matches `10 hours` and `27 hours` examples, while `S4A` (p. 1, general 24h block formula) did not enter Top 3. Splitting §4 across p. 1 and p. 2 weakens formula+example co-retrieval on numeric queries. |
| **Q5** | Is GST charged on security deposits and when are deposits returned? | `RW-POL-01`, §5, p. 2 | 1. `RW-POL-01-S5` (p2: 33.48)<br>2. `RW-POL-02-S4-5` (p1: 23.58)<br>3. `RW-POL-03-S1-4` (p1: 17.05) | **Yes (Rank 1)** | Top 1 has deposit rules + gateway visibility note; cancellation deposit rules follow at Ranks 2–3. |
| **Q6** | What happens if a customer neither cancels nor picks up within 60 minutes? | `RW-POL-01`, §7, p. 2 | 1. `RW-POL-01-S7` (p2: 33.27)<br>2. `RW-POL-03-S1-4` (p1: 13.90)<br>3. `RW-POL-04-ANNA` (p3: 10.23) | **Yes (Rank 1)** | None; `60 minutes` + `pickup` cleanly pins the No-Show clause. |
| **Q7** | For bookings made before 1 July 2026, what is the refund if cancelled 12 hours before pickup? | `RW-POL-02`, Scope & §1, p. 1 | 1. `RW-POL-03-ANN1` (p2: 35.80)<br>2. `RW-POL-02-SCOPE` (p1: 35.52)<br>3. `RW-POL-02-S1` (p1: 34.48) | **Yes (In Top 3; Rank 1 was v2)** | **Temporal negation weakness:** BM25 does not parse `"before 1 July 2026"` vs. `"on or after 1 July 2026"`, and `RW-POL-03-ANN1` also contains `"12 hours"`, edging out `RW-POL-02-SCOPE` by 0.28 points. Mitigated when `top_k >= 3` or via `policy_ids` filtering in the later calculator/orchestrator layer. |
| **Q8** | If a customer booked in August 2026 and cancels 15 hours before pickup, what refund applies? | `RW-POL-03`, Annexure 1, p. 2 | 1. `RW-POL-02-S1` (p1: 26.79)<br>2. `RW-POL-03-S1-4` (p1: 21.93)<br>3. `RW-POL-03-ANN1` (p2: 19.48) | **Yes (In Top 3; Rank 1 was v1)** | **Month-date reasoning gap:** Pure lexical BM25 cannot infer that `"August 2026"` is after `"1 July 2026"`, so v1 (`RW-POL-02-S1`) outscored v2 (`RW-POL-03-ANN1`). Future deterministic date routing (`booked_at >= 2026-06-30 18:30:00 UTC`) will pass `policy_ids=["RW-POL-03"]` or compute the slab directly. |
| **Q9** | Why does v2 say wider full-refund window when Annexure 1 requires 48 hours? | `RW-POL-03`, Scope / Annexure 1, p. 1–2 | 1. `RW-POL-03-ANN1` (p2: 48.51)<br>2. `RW-POL-03-SCOPE` (p1: 47.58)<br>3. `RW-POL-03-S1-4` (p1: 18.98) | **Yes (Rank 1 & 2)** | None; both conflicting chunks and `policy_discrepancy` metadata are retrieved at Ranks 1–2. |
| **Q10** | How are late return fees calculated if someone is 1 hour 10 minutes late? | `RW-POL-04`, §1.1–1.4, p. 1 | 1. `RW-POL-04-S1` (p1: 35.22)<br>2. `RW-POL-04-S2` (p2: 24.13)<br>3. `RW-POL-04-ANNA` (p3: 19.28) | **Yes (Rank 1)** | None; formula + started-hour example ranked #1. |
| **Q11** | What is the late return fee per hour for an Ultraviolette F77 or Royal Enfield Classic 350? | `RW-POL-04`, §1.5, p. 1–2 | 1. `RW-POL-04-S1-5A` (p1: 49.42)<br>2. `RW-POL-04-S1-5B` (p2: 38.78)<br>3. `RW-POL-04-S1` (p1: 22.66) | **Yes (Rank 1 & 2)** | None; both parts of §1.5 retrieved at Ranks 1 and 2. |
| **Q12** | Does a GOLD member pay a late fee if they return 30 minutes late vs 31 minutes late? | `RW-POL-04`, Annexure A, p. 3 | 1. `RW-POL-04-ANNA` (p3: 36.96)<br>2. `RW-POL-04-S1` (p1: 24.94)<br>3. `RW-POL-04-S2` (p2: 17.13) | **Yes (Rank 1)** | None; scanned Annexure A retrieved at Rank 1, supported by §1 at Rank 2. |
| **Q13** | What happens if an EV is returned with 9% battery versus exactly 10% battery? | `RW-POL-05` Fig 2 (p. 2) & `RW-POL-04` §2 (p. 2) | 1. `RW-POL-05-FIG2` (p2: 42.34)<br>2. `RW-POL-04-S2` (p2: 35.21)<br>3. `RW-POL-05-S5` (p2: 16.28) | **Yes (Rank 1 & 2)** | None; Figure 2 boundary rule and Penalty Schedule §2 are Ranks 1–2. |
| **Q14** | If a damage claim is OPEN or DISPUTED, has the customer been charged? | `RW-POL-04`, §3, p. 2 | 1. `RW-POL-04-S3` (p2: 40.97)<br>2. `RW-POL-01-S8` (p2: 9.86)<br>3. `RW-POL-05-S5` (p2: 8.54) | **Yes (Rank 1)** | None; massive score gap over unrelated chunks. |
| **Q15** | What is the typical city range and home charging time of an Ather 450X and Oben Rorr? | `RW-POL-05`, §1, p. 1 | 1. `RW-POL-05-S1` (p1: 63.28)<br>2. `RW-POL-05-S5` (p2: 30.65)<br>3. `RW-POL-04-S1-5A` (p1: 23.05) | **Yes (Rank 1)** | None. |
| **Q16** | What are the steps to charge a RideWise EV and can I charge at home? | `RW-POL-05`, §2–4 & Fig 1 (p. 1) + §5 (p. 2) | 1. `RW-POL-05-S5` (p2: 35.37)<br>2. `RW-POL-05-S2-4` (p1: 27.67)<br>3. `RW-POL-05-S1` (p1: 21.09) | **Yes (Rank 1 & 2)** | Both home-charging FAQ (§5) and 5-step Figure 1 (§2–4) appear in Top 2. |
| **Q17** | What should I do if the battery runs out mid-trip or a battery warning light turns on? | `RW-POL-05`, §5, p. 2 | 1. `RW-POL-05-S5` (p2: 34.27)<br>2. `RW-POL-05-S2-4` (p1: 11.12)<br>3. `RW-POL-05-FIG2` (p2: 9.36) | **Yes (Rank 1)** | None. |
| **Q18** | How do I contact RideWise support and what are their working hours? | `RW-POL-01`, §9, p. 3 | 1. `RW-POL-01-S9` (p3: 47.06)<br>2. `RW-POL-04-S1` (p1: 6.03)<br>3. `RW-POL-03-ANN1` (p2: 4.20) | **Yes (Rank 1)** | None. |

---

## 2. Summary Metrics & Honest Assessment

- **Queries Tested:** 18 realistic natural-language queries (plus 4 out-of-scope queries in `test_policy_service.py` that correctly returned `[]`).
- **Expected Source in Top-1:** **15 / 18 (83.3%)**
- **Expected Source in Top-3:** **17 / 18 (94.4%)** (`Q7` and `Q8` have the exact target in Top 3; `Q4` retrieved `S4B` with worked examples at Rank 1, though `S4A` with the general 24h-block rule fell outside Top 3).
- **Identified Retrieval Weaknesses:**
  1. **Temporal / Date Comparison Blindness (`Q7`, `Q8`):** Lexical BM25 cannot evaluate calendar inequalities such as *"August 2026 >= 1 July 2026"* or *"before 1 July 2026"*. In later stages, deterministic date logic should resolve the applicable policy version (`RW-POL-02` vs. `RW-POL-03`) and pass `policy_ids`, or supply both chunks via `top_k >= 3`.
  2. **Page-Split Clauses (`Q4`):** Splitting `RW-POL-01` Section 4 across Page 1 (`S4A` formula) and Page 2 (`S4B` worked examples) preserves strict 1-to-1 integer page citation, at the cost that queries mentioning only example durations (`10 hours`, `27 hours`) match `S4B` without pulling `S4A` unless `top_k` is higher or the calculator handles pricing directly.
  3. **No Semantic Paraphrase Embeddings:** Very abstract phrasing with zero overlapping stems/synonyms could miss keyword matches; however, for a 27-chunk domain pack, BM25 + targeted synonyms already achieves 94.4% Top-3 recall with zero external API latency or failure risk.
