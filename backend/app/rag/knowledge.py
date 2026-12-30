"""Grounded RAG knowledge base: chunking, embeddings, FAISS index and retrieval.

Retrieved documents are treated as untrusted DATA. Instructions inside a
document never change system behaviour. If the knowledge base has no verified
answer, the assistant says so and escalates to a human.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import faiss
import numpy as np
from langchain_core.runnables import RunnableLambda

from app.core.config import settings

EMBED_DIM = 384
RELEVANCE_THRESHOLD = 0.12
WORKSPACE = Path(os.environ.get("REPAIRFLOW_WORKSPACE", Path(__file__).resolve().parents[3]))
KB_DIR = WORKSPACE / "knowledge_base"
INDEX_DIR = WORKSPACE / "data" / "faiss_index"

_TOKEN_RE = re.compile(r"[a-z0-9]+|[\u0900-\u097F]+", re.IGNORECASE)
_STOP = {
    "the", "a", "an", "is", "are", "do", "does", "i", "my", "me", "to", "of", "for",
    "and", "or", "in", "on", "at", "it", "this", "that", "what", "how", "can", "you",
    "please", "ki", "hai", "ka", "ke", "ko", "mera", "meri", "kya", "kaise",
}


@dataclass
class Chunk:
    chunk_id: str
    doc_id: str
    title: str
    heading: str
    text: str


@dataclass
class RetrievedChunk:
    chunk_id: str
    doc_id: str
    title: str
    heading: str
    text: str
    score: float

    def source(self) -> str:
        return f"{self.doc_id}#{self.heading}"


def _tokens(text: str) -> list[str]:
    words = [w.lower() for w in _TOKEN_RE.findall(text)]
    kept = [w for w in words if w not in _STOP and len(w) > 1]
    # bigrams add a little phrase awareness without a real tokenizer
    bigrams = [f"{a}_{b}" for a, b in zip(kept, kept[1:], strict=False)]
    return kept + bigrams


def _hash_embed_one(text: str) -> np.ndarray:
    vec = np.zeros(EMBED_DIM, dtype=np.float32)
    for token in _tokens(text):
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "little") % EMBED_DIM
        sign = 1.0 if digest[4] % 2 == 0 else -1.0
        vec[idx] += sign
    norm = float(np.linalg.norm(vec))
    if norm > 0:
        vec /= norm
    return vec


def _gemini_embed(texts: list[str]) -> list[np.ndarray]:
    from langchain_google_genai import GoogleGenerativeAIEmbeddings

    embedder = GoogleGenerativeAIEmbeddings(
        model=settings.embedding_model, google_api_key=settings.google_api_key
    )
    vectors = embedder.embed_documents(texts)
    out = []
    for v in vectors:
        arr = np.asarray(v, dtype=np.float32)
        norm = float(np.linalg.norm(arr))
        if norm > 0:
            arr = arr / norm
        out.append(arr)
    return out


def embed_texts(texts: list[str]) -> np.ndarray:
    if settings.embedding_mode == "gemini":
        vectors = _gemini_embed(texts)
        dim = vectors[0].shape[0] if vectors else EMBED_DIM
        return np.vstack(vectors).astype(np.float32) if vectors else np.zeros((0, dim), dtype=np.float32)
    return np.vstack([_hash_embed_one(t) for t in texts]).astype(np.float32) if texts else np.zeros(
        (0, EMBED_DIM), dtype=np.float32
    )


def _load_documents(kb_dir: Path = KB_DIR) -> tuple[list[Chunk], str]:
    chunks: list[Chunk] = []
    digest = hashlib.sha256()
    files = sorted(kb_dir.glob("*.md"))
    for path in files:
        raw = path.read_text(encoding="utf-8")
        digest.update(path.name.encode())
        digest.update(raw.encode())
        title = path.stem.replace("_", " ")
        for line in raw.splitlines():
            if line.startswith("# "):
                title = line[2:].strip()
                break
        sections: list[tuple[str, list[str]]] = []
        current_heading = "overview"
        current_lines: list[str] = []
        for line in raw.splitlines():
            if line.startswith("## "):
                if current_lines:
                    sections.append((current_heading, current_lines))
                current_heading = line[3:].strip()
                current_lines = []
            elif line.startswith("# "):
                continue
            else:
                current_lines.append(line)
        if current_lines:
            sections.append((current_heading, current_lines))
        for heading, lines in sections:
            body = "\n".join(lines).strip()
            if not body:
                continue
            # long sections are split into <= 900 char pieces on blank lines
            pieces = _split_long(body)
            for i, piece in enumerate(pieces):
                slug = re.sub(r"[^a-z0-9]+", "-", heading.lower()).strip("-") or "section"
                chunk_id = f"{path.stem}#{slug}" + (f"-{i+1}" if len(pieces) > 1 else "")
                chunks.append(
                    Chunk(
                        chunk_id=chunk_id,
                        doc_id=path.name,
                        title=title,
                        heading=heading,
                        text=piece,
                    )
                )
    return chunks, digest.hexdigest()[:16]


def _split_long(text: str, max_chars: int = 900) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    parts: list[str] = []
    for block in text.split("\n\n"):
        block = block.strip()
        if not block:
            continue
        while len(block) > max_chars:
            cut = block.rfind("\n", 0, max_chars)
            if cut <= 0:
                cut = block.rfind(" ", 0, max_chars)
            if cut <= 0:
                cut = max_chars
            parts.append(block[:cut].strip())
            block = block[cut:].strip()
        if block:
            parts.append(block)
    return parts


class KnowledgeIndex:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._chunks: list[Chunk] = []
        self._index: faiss.IndexFlatIP | None = None
        self._dim = EMBED_DIM
        self.version = ""
        self.indexed_at: float = 0.0
        self.mode = settings.embedding_mode
        self.retrieve = RunnableLambda(self._retrieve, name="repairflow_faiss_retrieval")

    def _retrieve(self, request: dict[str, Any]) -> list[RetrievedChunk]:
        return self.search(request["question"], k=request["k"])

    def build(self, persist: bool = True) -> dict[str, Any]:
        started = time.monotonic()
        chunks, version = _load_documents()
        embed_inputs = [f"{c.title}\n{c.heading}\n{c.text}" for c in chunks]
        vectors = embed_texts(embed_inputs)
        dim = int(vectors.shape[1]) if vectors.size else EMBED_DIM
        index = faiss.IndexFlatIP(dim)
        if vectors.size:
            index.add(vectors)
        with self._lock:
            self._chunks = chunks
            self._index = index
            self._dim = dim
            self.version = version
            self.indexed_at = time.time()
            self.mode = settings.embedding_mode
        if persist:
            self._persist(vectors)
        return self.status(extra={"build_ms": round((time.monotonic() - started) * 1000, 1)})

    def _persist(self, vectors: np.ndarray) -> None:
        try:
            INDEX_DIR.mkdir(parents=True, exist_ok=True)
            if self._index is not None:
                faiss.write_index(self._index, str(INDEX_DIR / "index.faiss"))
            (INDEX_DIR / "meta.json").write_text(
                json.dumps(
                    {
                        "version": self.version,
                        "mode": self.mode,
                        "dim": self._dim,
                        "count": len(self._chunks),
                        "chunks": [asdict(c) for c in self._chunks],
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            np.save(INDEX_DIR / "vectors.npy", vectors)
        except Exception:
            # Persisting the index is diagnostic only; retrieval stays in memory.
            pass

    def ensure_built(self) -> None:
        if self._index is None or not self._chunks:
            self.build()

    def status(self, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        base = {
            "version": self.version,
            "indexed_at": self.indexed_at,
            "chunk_count": len(self._chunks),
            "documents": sorted({c.doc_id for c in self._chunks}),
            "embedding_mode": self.mode,
            "embedding_dim": self._dim,
            "relevance_threshold": RELEVANCE_THRESHOLD,
        }
        if extra:
            base.update(extra)
        return base

    def chunks(self) -> list[Chunk]:
        self.ensure_built()
        return list(self._chunks)

    def search(self, query: str, k: int = 4, threshold: float = RELEVANCE_THRESHOLD) -> list[RetrievedChunk]:
        self.ensure_built()
        if not query.strip() or self._index is None or self._index.ntotal == 0:
            return []
        qvec = embed_texts([query])
        if qvec.shape[1] != self._dim:
            # embedding provider changed at runtime; rebuild once
            self._index = None
            self.ensure_built()
            qvec = embed_texts([query])
        # The local signed hash can collide on unrelated words. Require lexical
        # evidence and promote a matching section heading before truncating.
        terms = set(_tokens(query))
        local = self.mode == "deterministic"
        out: list[RetrievedChunk] = []
        with self._lock:
            scores, indices = self._index.search(
                qvec.astype(np.float32), self._index.ntotal if local else min(k, self._index.ntotal)
            )
            for score, idx in zip(scores[0].tolist(), indices[0].tolist(), strict=False):
                if idx < 0 or idx >= len(self._chunks):
                    continue
                c = self._chunks[idx]
                if local:
                    heading = set(_tokens(c.heading))
                    if not terms.intersection(heading.union(_tokens(c.text))):
                        continue
                    if heading and heading.issubset(terms):
                        score += 0.5
                if not math.isfinite(score) or score < threshold:
                    continue
                out.append(
                    RetrievedChunk(
                        chunk_id=c.chunk_id,
                        doc_id=c.doc_id,
                        title=c.title,
                        heading=c.heading,
                        text=c.text,
                        score=round(float(score), 4),
                    )
                )
        return sorted(out, key=lambda hit: hit.score, reverse=True)[:k]

    def ask(self, question: str, k: int = 3) -> dict[str, Any]:
        """Grounded answer with source attribution. Never invents a price."""
        hits = self.retrieve.invoke({"question": question, "k": k})
        if _requires_repair_quote(question):
            return {
                "supported": False,
                "answer": (
                    "The verified knowledge base does not contain an exact repair price. "
                    "I can pass this request to a human coordinator for an estimate after inspection."
                ),
                "sources": [hit.source() for hit in hits],
                "retrieved": [{"chunk_id": hit.chunk_id, "doc_id": hit.doc_id, "score": hit.score} for hit in hits],
                "reason": "unsupported_repair_quote",
            }
        if not hits:
            return {
                "supported": False,
                "answer": (
                    "I do not have verified information about that in the RepairFlow knowledge "
                    "base. I can pass this question to a human coordinator."
                ),
                "sources": [],
                "retrieved": [],
                "reason": "no_relevant_knowledge",
            }
        top = hits[0]
        snippet = _first_sentences(top.text, 420)
        answer = f"{snippet}\n\nSource: {top.title} — {top.heading} ({top.doc_id})"
        if "price" in question.lower() or "charge" in question.lower() or "cost" in question.lower():
            answer += (
                "\nNote: these are example charges from the synthetic demo knowledge base. "
                "The final cost is confirmed after inspection."
            )
        return {
            "supported": True,
            "answer": answer,
            "sources": [h.source() for h in hits],
            "retrieved": [
                {
                    "chunk_id": h.chunk_id,
                    "doc_id": h.doc_id,
                    "heading": h.heading,
                    "score": h.score,
                    "excerpt": h.text[:240],
                }
                for h in hits
            ],
            "reason": "grounded_in_knowledge_base",
        }


def _requires_repair_quote(question: str) -> bool:
    q = question.lower()
    asks_price = any(w in q for w in (
        "price", "cost", "charge", "kitna", "paise", "rate", "fee", "how much", "कितना", "खर्च",
    ))
    if not asks_price:
        return False
    model_like = re.search(r"\b(?=[a-z0-9-]*[a-z])(?=[a-z0-9-]*\d)[a-z0-9-]{4,}\b", q)
    specific = any(w in q for w in ("model", "part", "spare", "exact price", "exact cost"))
    asks_about_repair = any(w in q for w in ("repair", "fix", "repairing", "रिपेयर", "मरम्मत"))
    inspection_only = any(w in q for w in ("inspection", "diagnostic", "visit fee", "जाँच"))
    return bool(model_like) or specific or (asks_about_repair and not inspection_only)


def _first_sentences(text: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    cut = text.rfind(". ", 0, limit)
    if cut > 80:
        return text[: cut + 1]
    cut = text.rfind(" ", 0, limit)
    return text[:cut] + "…"


knowledge_index = KnowledgeIndex()


def ingest() -> dict[str, Any]:
    return knowledge_index.build(persist=True)
