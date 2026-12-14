"""Structured policy knowledge base loader and deterministic BM25 retrieval engine.

This module operates completely independently of any LLM, embedding API, or
vector database. It loads ``data/policies.json`` and ``data/policy_registry.json``,
validates structural integrity, and retrieves relevant policy chunks with exact
document, version, section, and PDF page attribution.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_POLICIES_PATH = PROJECT_ROOT / "data" / "policies.json"
DEFAULT_REGISTRY_PATH = PROJECT_ROOT / "data" / "policy_registry.json"

REQUIRED_DOC_FIELDS: tuple[str, ...] = (
    "document_id",
    "title",
    "version",
    "effective_date",
    "scope",
    "source_filename",
    "metadata",
)

REQUIRED_CHUNK_FIELDS: tuple[str, ...] = (
    "chunk_id",
    "document_id",
    "version",
    "section",
    "section_title",
    "page",
    "category",
    "keywords",
    "content",
    "conditions_and_exceptions",
    "audience",
)

STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "been",
        "but",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "for",
        "from",
        "get",
        "got",
        "had",
        "has",
        "have",
        "he",
        "her",
        "here",
        "hers",
        "him",
        "his",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "just",
        "let",
        "may",
        "me",
        "might",
        "more",
        "must",
        "my",
        "no",
        "not",
        "now",
        "of",
        "on",
        "or",
        "our",
        "out",
        "please",
        "she",
        "should",
        "so",
        "some",
        "still",
        "such",
        "tell",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "to",
        "up",
        "us",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "would",
        "you",
        "your",
    }
)

# High-frequency domain wrapper words that should not match an unrelated query alone.
GENERIC_META_TERMS: frozenset[str] = frozenset(
    {
        "ridewise",
        "policy",
        "rule",
        "explain",
        "happen",
        "need",
        "want",
        "know",
        "apply",
        "applies",
        "mean",
        "work",
        "make",
    }
)

LEMMA_MAP: dict[str, str] = {
    "cancellations": "cancel",
    "cancellation": "cancel",
    "cancelled": "cancel",
    "canceled": "cancel",
    "cancelling": "cancel",
    "cancels": "cancel",
    "refunds": "refund",
    "refunded": "refund",
    "refunding": "refund",
    "refundable": "refund",
    "charges": "charge",
    "charged": "charge",
    "charging": "charge",
    "penalties": "penalty",
    "damages": "damage",
    "damaged": "damage",
    "bookings": "booking",
    "booked": "book",
    "rentals": "rental",
    "renting": "rent",
    "rented": "rent",
    "batteries": "battery",
    "returns": "return",
    "returned": "return",
    "returning": "return",
    "vehicles": "vehicle",
    "scooters": "scooter",
    "bikes": "bike",
    "tiers": "tier",
    "hours": "hour",
    "hrs": "hour",
    "hr": "hour",
    "minutes": "minute",
    "mins": "minute",
    "min": "minute",
    "days": "day",
    "policies": "policy",
    "rules": "rule",
    "hubs": "hub",
    "keys": "key",
    "fees": "fee",
    "deposits": "deposit",
    "instalments": "installment",
    "instalment": "installment",
    "installments": "installment",
    "licence": "license",
    "licences": "license",
    "licenses": "license",
    "statuses": "status",
    "claims": "claim",
    "claimed": "claim",
    "disputed": "dispute",
    "disputes": "dispute",
    "waived": "waive",
    "waives": "waive",
    "verified": "verify",
    "verification": "verify",
    "rejected": "reject",
    "rejects": "reject",
    "models": "model",
    "examples": "example",
    "instructions": "instruction",
    "steps": "step",
    "ranges": "range",
    "timelines": "timeline",
    "contravention": "contradiction",
    "contradictions": "contradiction",
    "discrepancies": "discrepancy",
    "applies": "apply",
    "happens": "happen",
    "explains": "explain",
    "working": "work",
    "sockets": "socket",
    "cables": "cable",
    "ports": "port",
    "zones": "zone",
    "levels": "level",
    "percent": "%",
    "percentage": "%",
}

QUERY_SYNONYMS: dict[str, tuple[str, ...]] = {
    "license": ("licence", "kyc", "eligibility"),
    "helpline": ("support", "contact", "phone", "email"),
    "support": ("contact", "phone", "email"),
    "contact": ("support", "phone", "email"),
    "breakdown": ("runs", "tow", "towing", "recovery", "fault"),
    "stranded": ("runs", "tow", "towing", "recovery"),
    "tow": ("towing", "recovery", "fault"),
    "towing": ("tow", "recovery", "fault"),
    "warning": ("light", "compartment"),
    "delay": ("late",),
    "overdue": ("late",),
    "grace": ("annexure", "gold", "30"),
    "cutoff": ("scope", "july", "2026", "booked_at"),
    "old": ("v1", "version", "1"),
    "new": ("v2", "version", "2"),
    "missed": ("noshow", "pickup"),
    "home": ("15a", "socket", "earthed", "cable"),
    "plug": ("15a", "socket", "cable"),
    "gateway": ("deposit", "payment", "shown"),
    "contradiction": ("discrepancy", "wider", "48"),
    "conflict": ("contradiction", "discrepancy", "wider", "48"),
    "scratch": ("damage",),
    "dent": ("damage",),
    "puncture": ("damage",),
    "bangalore": ("bengaluru",),
    "tax": ("gst", "18%"),
}

MIN_RELEVANCE_SCORE = 1.15


class PolicyStoreError(RuntimeError):
    """Raised when the policy knowledge base or registry is missing or invalid."""


def _normalize_text(text: str) -> str:
    """Normalize punctuation, unit forms, and compound terms before tokenization."""
    lowered = text.lower()
    lowered = re.sub(r"\bno[\s-]+shows?\b", " noshow ", lowered)
    lowered = re.sub(r"\b(\d+)\s*%", r" \1% ", lowered)
    lowered = re.sub(r"\b15\s*a\b", " 15a ", lowered)
    lowered = re.sub(r"\b1\.5\s*x\b", " 1.5x ", lowered)
    lowered = re.sub(r"support@ridewise\.example", " support_email ", lowered)
    lowered = re.sub(r"\+91[\s-]?80[\s-]?4000[\s-]?1234", " support_phone ", lowered)
    return lowered


def tokenize(text: str, *, remove_stopwords: bool = True) -> list[str]:
    """Tokenize and lemmatize text into normalized search tokens."""
    normalized = _normalize_text(text)
    raw_tokens = re.findall(r"[a-z0-9_.]+%?", normalized)
    tokens: list[str] = []
    for tok in raw_tokens:
        tok = tok.strip("._")
        if not tok:
            continue
        # Handle "10%" cleanly while also indexing "10"
        if tok.endswith("%") and len(tok) > 1:
            num_part = tok[:-1]
            if not remove_stopwords or tok not in STOPWORDS:
                tokens.append(tok)
            if num_part.isdigit():
                tokens.append(num_part)
            continue
        mapped = LEMMA_MAP.get(tok, tok)
        if remove_stopwords and mapped in STOPWORDS:
            continue
        tokens.append(mapped)
    return tokens


def _flatten_structured_data(obj: Any) -> str:
    """Flatten nested JSON dicts/lists into searchable text."""
    if obj is None:
        return ""
    if isinstance(obj, dict):
        return " ".join(f"{k} {_flatten_structured_data(v)}" for k, v in obj.items())
    if isinstance(obj, list):
        return " ".join(_flatten_structured_data(item) for item in obj)
    return str(obj)


@dataclass
class _IndexedChunk:
    raw: dict[str, Any]
    doc_meta: dict[str, Any]
    title_tf: Counter[str]
    keywords_tf: Counter[str]
    body_tf: Counter[str]
    all_tokens: set[str]
    title_len: int
    keywords_len: int
    body_len: int


class PolicyKnowledgeBase:
    """Validated in-memory RideWise policy knowledge base with BM25 search."""

    def __init__(
        self,
        documents: list[dict[str, Any]],
        chunks: list[dict[str, Any]],
        source_path: Path,
    ) -> None:
        self.source_path = source_path
        self.documents = documents
        self.documents_by_id: dict[str, dict[str, Any]] = {
            doc["document_id"]: doc for doc in documents
        }
        self.chunks = chunks
        self._indexed: list[_IndexedChunk] = []
        self._df: Counter[str] = Counter()
        self._avg_title_len = 1.0
        self._avg_keywords_len = 1.0
        self._avg_body_len = 1.0
        self._build_index()

    def _build_index(self) -> None:
        indexed: list[_IndexedChunk] = []
        df: Counter[str] = Counter()
        total_title = 0
        total_kw = 0
        total_body = 0

        for chunk in self.chunks:
            doc = self.documents_by_id[chunk["document_id"]]
            title_text = f"{chunk['section']} {chunk['section_title']} {chunk['category']} {doc['title']}"
            keywords_text = " ".join(str(k) for k in chunk["keywords"])
            conditions_text = " ".join(str(c) for c in chunk["conditions_and_exceptions"])
            structured_text = _flatten_structured_data(chunk.get("structured_data"))
            discrepancy_text = _flatten_structured_data(chunk.get("policy_discrepancy"))
            body_text = " ".join(
                part
                for part in (
                    chunk["content"],
                    conditions_text,
                    structured_text,
                    discrepancy_text,
                    doc["scope"],
                )
                if part
            )

            title_tokens = tokenize(title_text)
            kw_tokens = tokenize(keywords_text)
            body_tokens = tokenize(body_text)

            all_tokens = set(title_tokens) | set(kw_tokens) | set(body_tokens)
            for tok in all_tokens:
                df[tok] += 1

            total_title += len(title_tokens)
            total_kw += len(kw_tokens)
            total_body += len(body_tokens)

            indexed.append(
                _IndexedChunk(
                    raw=chunk,
                    doc_meta=doc,
                    title_tf=Counter(title_tokens),
                    keywords_tf=Counter(kw_tokens),
                    body_tf=Counter(body_tokens),
                    all_tokens=all_tokens,
                    title_len=max(len(title_tokens), 1),
                    keywords_len=max(len(kw_tokens), 1),
                    body_len=max(len(body_tokens), 1),
                )
            )

        n = max(len(indexed), 1)
        self._indexed = indexed
        self._df = df
        self._avg_title_len = max(total_title / n, 1.0)
        self._avg_keywords_len = max(total_kw / n, 1.0)
        self._avg_body_len = max(total_body / n, 1.0)

    def _idf(self, term: str) -> float:
        n = len(self._indexed)
        df = self._df.get(term, 0)
        return math.log(1.0 + (n - df + 0.5) / (df + 0.5))

    @staticmethod
    def _bm25_tf(tf: int, doc_len: int, avg_len: float, k1: float = 1.4, b: float = 0.65) -> float:
        if tf <= 0:
            return 0.0
        denom = tf + k1 * (1.0 - b + b * (doc_len / avg_len))
        return (tf * (k1 + 1.0)) / denom

    def search(
        self,
        query: str,
        top_k: int = 5,
        policy_ids: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Search indexed policy chunks for a natural-language query."""
        if not isinstance(query, str) or not query.strip():
            return []
        if top_k <= 0:
            return []

        allowed_ids: set[str] | None = None
        if policy_ids is not None:
            allowed_ids = {pid.strip().upper() for pid in policy_ids if pid and pid.strip()}
            if not allowed_ids:
                return []

        base_tokens = tokenize(query)
        substantive_tokens = [t for t in base_tokens if t not in GENERIC_META_TERMS]
        if not substantive_tokens:
            return []

        # Deduplicated weighted query terms: primary terms = 1.0, synonyms = 0.45.
        query_weights: dict[str, float] = {}
        for tok in substantive_tokens:
            query_weights[tok] = max(query_weights.get(tok, 0.0), 1.0)
            for syn in QUERY_SYNONYMS.get(tok, ()):
                if syn not in query_weights:
                    query_weights[syn] = 0.45

        q_lower = query.lower()
        scored_results: list[tuple[float, dict[str, Any]]] = []
        seen_chunk_ids: set[str] = set()

        for item in self._indexed:
            doc_id = item.raw["document_id"]
            if allowed_ids is not None and doc_id.upper() not in allowed_ids:
                continue

            # Require at least one primary substantive token OR two synonym hits to avoid noise.
            primary_hits = sum(1 for tok in set(substantive_tokens) if tok in item.all_tokens)
            total_hits = sum(1 for tok in query_weights if tok in item.all_tokens)
            if primary_hits == 0 and total_hits < 2:
                continue

            score = 0.0
            for term, q_weight in query_weights.items():
                if term not in item.all_tokens:
                    continue
                idf = self._idf(term)
                title_score = 2.5 * self._bm25_tf(
                    item.title_tf.get(term, 0), item.title_len, self._avg_title_len
                )
                kw_score = 2.0 * self._bm25_tf(
                    item.keywords_tf.get(term, 0), item.keywords_len, self._avg_keywords_len
                )
                body_score = 1.0 * self._bm25_tf(
                    item.body_tf.get(term, 0), item.body_len, self._avg_body_len
                )
                score += q_weight * idf * (title_score + kw_score + body_score)

            # Precision phrase / intent boosts for unambiguous domain signals.
            chunk_id = item.raw["chunk_id"]
            if ("v1" in q_lower or "version 1" in q_lower) and doc_id == "RW-POL-02":
                score += 2.0
            if ("v2" in q_lower or "version 2" in q_lower or "annexure 1" in q_lower) and doc_id == "RW-POL-03":
                score += 2.0
            if ("contradict" in q_lower or "discrepancy" in q_lower or "wider full-refund" in q_lower) and (
                item.raw.get("policy_discrepancy")
            ):
                score += 2.5
            if ("annexure a" in q_lower or "grace" in q_lower or "gold" in q_lower) and chunk_id == "RW-POL-04-ANNA":
                score += 2.0
            if ("10%" in q_lower or "amber" in q_lower or "red" in q_lower or "figure 2" in q_lower) and chunk_id in {
                "RW-POL-05-FIG2",
                "RW-POL-04-S2",
            }:
                score += 1.5
            if ("figure 1" in q_lower or "charging step" in q_lower or "how to charge" in q_lower) and chunk_id == "RW-POL-05-S2-4":
                score += 1.5

            if score < MIN_RELEVANCE_SCORE:
                continue

            if chunk_id in seen_chunk_ids:
                continue
            seen_chunk_ids.add(chunk_id)

            result: dict[str, Any] = {
                "chunk_id": chunk_id,
                "document_id": doc_id,
                "version": str(item.raw["version"]),
                "section": str(item.raw["section"]),
                "section_title": str(item.raw["section_title"]),
                "page": int(item.raw["page"]),
                "content": str(item.raw["content"]),
                "keywords": list(item.raw["keywords"]),
                "score": round(score, 4),
                "category": str(item.raw["category"]),
                "audience": str(item.raw["audience"]),
                "conditions_and_exceptions": list(item.raw["conditions_and_exceptions"]),
                "source_filename": str(item.doc_meta["source_filename"]),
            }
            if "structured_data" in item.raw:
                result["structured_data"] = item.raw["structured_data"]
            if "policy_discrepancy" in item.raw:
                result["policy_discrepancy"] = item.raw["policy_discrepancy"]

            scored_results.append((score, result))

        scored_results.sort(key=lambda pair: pair[0], reverse=True)
        return [item for _, item in scored_results[:top_k]]


def load_policy_knowledge_base(
    policies_path: str | Path | None = None,
) -> PolicyKnowledgeBase:
    """Load and validate ``data/policies.json`` into a ``PolicyKnowledgeBase``."""
    target = Path(policies_path) if policies_path is not None else DEFAULT_POLICIES_PATH
    resolved = target.expanduser().resolve()

    if not resolved.exists():
        raise PolicyStoreError(f"Policy knowledge base file not found: {resolved}")
    if not resolved.is_file():
        raise PolicyStoreError(f"Policy knowledge base path is not a file: {resolved}")

    try:
        raw_text = resolved.read_text(encoding="utf-8")
        payload = json.loads(raw_text)
    except (OSError, json.JSONDecodeError) as exc:
        raise PolicyStoreError(
            f"Failed to read or parse policy knowledge base '{resolved}': {exc}"
        ) from exc

    if not isinstance(payload, dict):
        raise PolicyStoreError("Policy knowledge base root must be a JSON object.")

    documents = payload.get("documents")
    chunks = payload.get("chunks")
    if not isinstance(documents, list) or len(documents) == 0:
        raise PolicyStoreError("Policy knowledge base 'documents' must be a non-empty list.")
    if not isinstance(chunks, list) or len(chunks) == 0:
        raise PolicyStoreError("Policy knowledge base 'chunks' must be a non-empty list.")

    doc_ids: set[str] = set()
    for idx, doc in enumerate(documents):
        if not isinstance(doc, dict):
            raise PolicyStoreError(f"Document entry at index {idx} must be a JSON object.")
        missing = [f for f in REQUIRED_DOC_FIELDS if f not in doc]
        if missing:
            raise PolicyStoreError(
                f"Document '{doc.get('document_id', idx)}' missing required fields: {missing}"
            )
        did = str(doc["document_id"])
        if did in doc_ids:
            raise PolicyStoreError(f"Duplicate document_id '{did}' in policies.json.")
        doc_ids.add(did)

    chunk_ids: set[str] = set()
    for idx, chunk in enumerate(chunks):
        if not isinstance(chunk, dict):
            raise PolicyStoreError(f"Chunk entry at index {idx} must be a JSON object.")
        missing = [f for f in REQUIRED_CHUNK_FIELDS if f not in chunk]
        if missing:
            raise PolicyStoreError(
                f"Chunk '{chunk.get('chunk_id', idx)}' missing required fields: {missing}"
            )
        cid = str(chunk["chunk_id"])
        if cid in chunk_ids:
            raise PolicyStoreError(f"Duplicate chunk_id '{cid}' in policies.json.")
        chunk_ids.add(cid)

        if str(chunk["document_id"]) not in doc_ids:
            raise PolicyStoreError(
                f"Chunk '{cid}' references unknown document_id '{chunk['document_id']}'."
            )
        if not isinstance(chunk["page"], int) or chunk["page"] < 1:
            raise PolicyStoreError(f"Chunk '{cid}' must have a positive integer 'page'.")
        if not isinstance(chunk["content"], str) or not chunk["content"].strip():
            raise PolicyStoreError(f"Chunk '{cid}' has empty 'content'.")
        if not isinstance(chunk["keywords"], list):
            raise PolicyStoreError(f"Chunk '{cid}' 'keywords' must be a list.")

    return PolicyKnowledgeBase(documents=documents, chunks=chunks, source_path=resolved)


def load_policy_registry(
    registry_path: str | Path | None = None,
) -> dict[str, Any]:
    """Load and validate ``data/policy_registry.json``."""
    target = Path(registry_path) if registry_path is not None else DEFAULT_REGISTRY_PATH
    resolved = target.expanduser().resolve()

    if not resolved.exists() or not resolved.is_file():
        raise PolicyStoreError(f"Policy registry file not found: {resolved}")

    try:
        payload = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PolicyStoreError(
            f"Failed to read or parse policy registry '{resolved}': {exc}"
        ) from exc

    if not isinstance(payload, dict) or not isinstance(payload.get("documents"), list):
        raise PolicyStoreError("Policy registry must contain a 'documents' list.")
    return payload


_DEFAULT_KB_CACHE: PolicyKnowledgeBase | None = None


def _get_default_kb() -> PolicyKnowledgeBase:
    global _DEFAULT_KB_CACHE
    if _DEFAULT_KB_CACHE is None:
        _DEFAULT_KB_CACHE = load_policy_knowledge_base()
    return _DEFAULT_KB_CACHE


def search_policies(
    query: str,
    top_k: int = 5,
    policy_ids: list[str] | None = None,
    policies_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Search RideWise policies using deterministic multi-field BM25 retrieval."""
    kb = (
        load_policy_knowledge_base(policies_path)
        if policies_path is not None
        else _get_default_kb()
    )
    return kb.search(query=query, top_k=top_k, policy_ids=policy_ids)
