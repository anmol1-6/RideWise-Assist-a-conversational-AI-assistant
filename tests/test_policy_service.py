"""Automated tests for RideWise Policy Knowledge Base and retrieval engine."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from ridewise_assist.policy_service import (  # noqa: E402
    PolicyStoreError,
    load_policy_knowledge_base,
    load_policy_registry,
    search_policies,
)

EXPECTED_DOC_IDS = {
    "RW-POL-01",
    "RW-POL-02",
    "RW-POL-03",
    "RW-POL-04",
    "RW-POL-05",
}


# ---------------------------------------------------------------------------
# Loading, registry & structural validation tests (Items 1-4, 18-19)
# ---------------------------------------------------------------------------


def test_knowledge_base_loads_successfully() -> None:
    kb = load_policy_knowledge_base()
    assert len(kb.documents) == 5
    assert len(kb.chunks) == 27


def test_all_five_policy_documents_and_ids_present() -> None:
    kb = load_policy_knowledge_base()
    assert set(kb.documents_by_id.keys()) == EXPECTED_DOC_IDS


def test_all_five_documents_have_source_metadata() -> None:
    kb = load_policy_knowledge_base()
    for doc in kb.documents:
        assert doc["source_filename"].endswith(".pdf")
        assert doc["version"]
        assert doc["effective_date"]
        assert doc["scope"]
        assert len(doc["metadata"]["sha256"]) == 64


def test_registry_matches_knowledge_base_chunks() -> None:
    kb = load_policy_knowledge_base()
    registry = load_policy_registry()
    assert registry["total_documents"] == 5
    assert registry["total_chunks"] == len(kb.chunks)
    reg_docs = {d["document_id"]: d for d in registry["documents"]}
    assert set(reg_docs.keys()) == EXPECTED_DOC_IDS
    for doc_id in EXPECTED_DOC_IDS:
        actual_chunks = [c for c in kb.chunks if c["document_id"] == doc_id]
        assert reg_docs[doc_id]["indexed_chunks"] == len(actual_chunks)
        assert reg_docs[doc_id]["sha256"] == kb.documents_by_id[doc_id]["metadata"]["sha256"]


def test_invalid_or_missing_policies_file_raises_clear_error(tmp_path: Path) -> None:
    with pytest.raises(PolicyStoreError, match="not found"):
        load_policy_knowledge_base(tmp_path / "missing.json")

    bad_json = tmp_path / "malformed.json"
    bad_json.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(PolicyStoreError, match="parse"):
        load_policy_knowledge_base(bad_json)

    empty_kb = tmp_path / "empty.json"
    empty_kb.write_text(json.dumps({"documents": [], "chunks": []}), encoding="utf-8")
    with pytest.raises(PolicyStoreError, match="non-empty"):
        load_policy_knowledge_base(empty_kb)


def test_page_references_present_and_valid() -> None:
    kb = load_policy_knowledge_base()
    for chunk in kb.chunks:
        max_pages = kb.documents_by_id[chunk["document_id"]]["metadata"]["page_count"]
        assert isinstance(chunk["page"], int)
        assert 1 <= chunk["page"] <= max_pages


def test_policy_v2_contradiction_preserved() -> None:
    results = search_policies(
        "Why does v2 say wider full-refund window when Annexure 1 requires 48 hours?",
        top_k=3,
    )
    assert len(results) >= 1
    doc_ids = {r["document_id"] for r in results}
    assert "RW-POL-03" in doc_ids
    discrepancies = [r.get("policy_discrepancy") for r in results if r.get("policy_discrepancy")]
    assert len(discrepancies) >= 1
    combined = json.dumps(discrepancies).lower()
    assert "48" in combined and "24" in combined


# ---------------------------------------------------------------------------
# Natural-language retrieval accuracy tests (Items 5-17, 20)
# ---------------------------------------------------------------------------


def test_policy_v1_refund_rules_retrieved() -> None:
    results = search_policies(
        "For bookings made before July 2026 under version 1, what refund do I get if I cancel 10 hours before pickup?",
        top_k=5,
        policy_ids=["RW-POL-02"],
    )
    assert len(results) >= 1
    assert results[0]["document_id"] == "RW-POL-02"
    combined = " ".join(r["content"] for r in results)
    assert "50%" in combined
    assert "24 hours" in combined


def test_policy_v2_refund_rules_and_signed_annexure_searchable() -> None:
    results = search_policies(
        "Under the revised version 2 policy, how much refund do I receive if I cancel 20 hours or 5 hours before pickup?",
        top_k=5,
    )
    assert len(results) >= 1
    annexure_hits = [r for r in results if r["chunk_id"] == "RW-POL-03-ANN1"]
    assert len(annexure_hits) == 1
    hit = annexure_hits[0]
    assert hit["document_id"] == "RW-POL-03"
    assert hit["page"] == 2
    assert "48 hours or more = 100%" in hit["content"]
    assert "75%" in hit["content"]
    assert "25%" in hit["content"]


def test_booking_creation_date_determines_policy_version() -> None:
    results = search_policies(
        "If I made my booking in June 2026 and cancel it in July 2026, which cancellation policy version applies?",
        top_k=4,
    )
    assert len(results) >= 1
    combined = " ".join(r["content"] for r in results).lower()
    assert "when the booking was made" in combined
    assert "1 july 2026" in combined


def test_gold_tier_grace_period_30_min_and_over_30_min_rules() -> None:
    results = search_policies(
        "How much late return grace period does a GOLD tier customer get, and what happens if they are 35 minutes late?",
        top_k=3,
    )
    assert len(results) >= 1
    top = results[0]
    assert top["document_id"] == "RW-POL-04"
    assert top["page"] == 3
    assert "up to and including 30 min" in top["content"]
    assert "more than 30 minutes late" in top["content"]
    assert "from the first minute" in top["content"]


def test_battery_below_10_pct_distinguishable_from_exactly_10_pct() -> None:
    results = search_policies(
        "Is there a low battery fee if I return an EV scooter at exactly 10% battery versus 8%?",
        top_k=4,
    )
    assert len(results) >= 1
    fig2_hits = [r for r in results if r["chunk_id"] == "RW-POL-05-FIG2"]
    assert len(fig2_hits) == 1
    hit = fig2_hits[0]
    assert hit["page"] == 2
    assert "Exactly 10% is not below 10%, so no fee is charged" in hit["content"]
    assert "₹150" in hit["content"]


def test_damage_claim_statuses_retrievable() -> None:
    results = search_policies(
        "When a damage claim is OPEN or DISPUTED, has the customer been charged yet?",
        top_k=3,
    )
    assert len(results) >= 1
    top = results[0]
    assert top["document_id"] == "RW-POL-04"
    assert top["page"] == 2
    assert "OPEN" in top["content"]
    assert "DISPUTED" in top["content"]
    assert "CHARGED" in top["content"]
    assert "WAIVED" in top["content"]


def test_kyc_statuses_retrievable() -> None:
    results = search_policies(
        "Can someone with PENDING or REJECTED KYC pick up a vehicle they booked in advance?",
        top_k=3,
    )
    assert len(results) >= 1
    top = results[0]
    assert top["document_id"] == "RW-POL-01"
    assert top["page"] == 1
    assert "VERIFIED" in top["content"]
    assert "PENDING" in top["content"]
    assert "REJECTED" in top["content"]


def test_ev_charging_instructions_retrievable() -> None:
    results = search_policies(
        "How do I charge a RideWise EV and can I plug it in at home?",
        top_k=4,
    )
    assert len(results) >= 1
    doc_ids = {r["document_id"] for r in results}
    assert "RW-POL-05" in doc_ids
    combined = " ".join(r["content"] for r in results)
    assert "Switch off the vehicle" in combined
    assert "15 A socket" in combined


def test_support_contact_information_retrievable() -> None:
    results = search_policies(
        "How do I reach customer support by phone or email and what are the helpline hours?",
        top_k=3,
    )
    assert len(results) >= 1
    top = results[0]
    assert top["document_id"] == "RW-POL-01"
    assert top["page"] == 3
    assert "support@ridewise.example" in top["content"]
    assert "+91 80 4000 1234" in top["content"]
    assert "7:00 AM to 11:00 PM IST" in top["content"]


def test_unrelated_queries_return_empty_without_fabrication() -> None:
    unrelated_queries = [
        "What is the best recipe for masala dosa?",
        "Who won the 2022 FIFA World Cup final?",
        "How do I configure Kubernetes ingress TLS certificates?",
        "Does RideWise sell espresso machines or pizza?",
    ]
    for query in unrelated_queries:
        assert search_policies(query, top_k=5) == []


def test_no_duplicate_chunks_and_top_k_respected() -> None:
    results = search_policies("cancellation refund deposit gst late fee", top_k=5)
    assert 1 <= len(results) <= 5
    chunk_ids = [r["chunk_id"] for r in results]
    assert len(chunk_ids) == len(set(chunk_ids))


def test_required_result_keys_present() -> None:
    results = search_policies("security deposit for bike vs scooter", top_k=2)
    assert len(results) >= 1
    required_keys = {
        "chunk_id",
        "document_id",
        "version",
        "section",
        "section_title",
        "page",
        "content",
        "keywords",
        "score",
    }
    for res in results:
        assert required_keys.issubset(set(res.keys()))
        assert isinstance(res["score"], float)
        assert res["score"] > 0.0
