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
        with self._lock:  # onnxruntime sessions are not re-entrant across our threads
            if query:
                vecs = list(self._model.query_embed(texts))
            else:
                vecs = list(self._model.embed(texts, batch_size=32))
        arr = np.asarray(vecs, dtype=np.float32)
        norms = np.linalg.norm(arr, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return arr / norms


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
