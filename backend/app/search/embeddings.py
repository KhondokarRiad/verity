"""Text embeddings for semantic search.

* ``fastembed``: BAAI/bge-small-en-v1.5 (384-d, ONNX, CPU, ~130 MB, no torch) - default.
* ``hash``: a deterministic hashing-trick embedding (word unigrams + bigrams). Used in
  tests/CI and as an automatic fallback if the model cannot be loaded, so search
  degrades gracefully instead of failing.
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

_TOKEN = re.compile(r"[a-z0-9]+")


class HashEmbedder:
    name = "hash"

    def __init__(self, dim: int = 384) -> None:
        self.dim = dim

    def embed(self, texts: list[str], *, query: bool = False) -> np.ndarray:
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, t in enumerate(texts):
            toks = _TOKEN.findall(t.lower())
            feats = toks + [f"{a}_{b}" for a, b in zip(toks, toks[1:], strict=False)]
            for f in feats:
                h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "little")
                out[i, h % self.dim] += 1.0 if (h >> 63) & 1 else -1.0
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return out / norms


class FastEmbedEmbedder:
    name = "fastembed"

    def __init__(self, model: str, dim: int, cache_dir: Path) -> None:
        from fastembed import TextEmbedding

        self.dim = dim
        self.model_name = model
        self._model = TextEmbedding(model_name=model, cache_dir=str(cache_dir), threads=2)
        self._lock = threading.Lock()

    def embed(self, texts: list[str], *, query: bool = False) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        # A batch is padded to its longest text, so one page chunk in a batch of short record summaries
        # makes every summary cost as much as a page (an AP ledger's 11 chunks: 2.2 s instead of 0.4 s).
        # Embed in length order, in batches of similar length.
        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
        arr = np.empty((len(texts), self.dim), dtype=np.float32)
        with self._lock:  # onnxruntime sessions are not re-entrant across our threads
            for batch in length_batches([len(texts[i]) for i in order]):
                idx = [order[i] for i in batch]
                part = [texts[i] for i in idx]
                vecs = self._model.query_embed(part) if query else self._model.embed(part, batch_size=len(part))
                arr[idx] = np.asarray(list(vecs), dtype=np.float32)
        norms = np.linalg.norm(arr, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return arr / norms


def length_batches(sorted_lengths: list[int], max_batch: int = 16, max_ratio: float = 1.5) -> list[list[int]]:
    """Split positions of an ascending length list into batches whose longest text is at most
    ``max_ratio`` times the shortest (plus a small floor, so tiny texts still batch together)."""
    batches: list[list[int]] = []
    cur: list[int] = []
    for i, n in enumerate(sorted_lengths):
        if cur and (len(cur) >= max_batch or n > max(sorted_lengths[cur[0]], 64) * max_ratio):
            batches.append(cur)
            cur = []
        cur.append(i)
    if cur:
        batches.append(cur)
    return batches


_embedder = None
_embedder_lock = threading.Lock()
_status: dict[str, str] = {}


def get_embedder(settings=None):
    global _embedder
    if _embedder is not None:
        return _embedder
    with _embedder_lock:
        if _embedder is not None:
            return _embedder
        if settings is None:
            from app.core.config import get_settings

            settings = get_settings()
        if settings.embedding_provider == "fastembed":
            try:
                _embedder = FastEmbedEmbedder(settings.embedding_model, settings.embedding_dim,
                                              settings.embedding_cache_dir)
                _status.update(provider="fastembed", model=settings.embedding_model)
            except Exception as exc:  # noqa: BLE001 - degrade gracefully
                log.warning("embedding model unavailable (%s); falling back to hashing embeddings", exc)
                _embedder = HashEmbedder(settings.embedding_dim)
                _status.update(provider="hash", reason=f"fastembed unavailable: {exc.__class__.__name__}")
        else:
            _embedder = HashEmbedder(settings.embedding_dim)
            _status.update(provider="hash")
        return _embedder


def embedder_status() -> dict[str, str]:
    return dict(_status) or {"provider": "not loaded"}


def reset_embedder() -> None:
    global _embedder
    _embedder = None
    _status.clear()
