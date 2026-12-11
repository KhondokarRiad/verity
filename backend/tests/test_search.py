"""Search building blocks: chunking, embedding batches, record summaries, the in-process vector cache."""

from __future__ import annotations

import numpy as np

from app.search.embeddings import HashEmbedder, length_batches
from app.search.index import chunk_text, embedding_text


def test_chunks_overlap_and_cover_the_text():
    text = " ".join(f"word{i}" for i in range(600))
    chunks = chunk_text(text, 400, 80)
    assert len(chunks) > 5 and all(len(c) <= 400 for c in chunks)
    assert chunks[0].split()[0] == "word0" and chunks[-1].split()[-1] == "word599"
    for a, b in zip(chunks, chunks[1:], strict=False):  # consecutive chunks share context
        assert set(a.split()[-3:]) & set(b.split()[:20])
    assert chunk_text("", 400, 80) == []


def test_embedding_text_is_compact():
    assert embedding_text("Invoice    No\n\n  INV-1   Total   12.50") == "Invoice No INV-1 Total 12.50"
    assert len(embedding_text("x " * 5000)) == 1000


def test_length_batches_never_mix_short_and_long_texts():
    lengths = sorted([40, 60, 120, 130, 140, 150, 900, 950, 1000] + [100] * 30)
    batches = length_batches(lengths, max_batch=16)
    assert sorted(i for b in batches for i in b) == list(range(len(lengths)))  # every text exactly once
    for b in batches:
        assert len(b) <= 16
        assert lengths[b[-1]] <= max(lengths[b[0]], 64) * 1.5
    assert length_batches([]) == []


def test_fastembed_batching_matches_single_embeddings(settings):
    from app.search.embeddings import get_embedder

    e = get_embedder(settings)
    texts = ["Invoice INV-104 from Acme Ltd total EUR 1250.00",
             " ".join(f"Line {i} Widget {i} 2 x 19.99 = 39.98" for i in range(40)),
             "Ledger entry BILL-7 Clark-Long LLC 358607.36 USD", "short"]
    together = e.embed(texts)
    alone = np.vstack([e.embed([t])[0] for t in texts])
    assert together.shape == (4, e.dim)
    np.testing.assert_allclose(together, alone, atol=1e-5)
    np.testing.assert_allclose(np.linalg.norm(together, axis=1), 1.0, atol=1e-5)


def test_hash_embedder_is_deterministic_and_normalised():
    e = HashEmbedder(64)
    a, b = e.embed(["late fee on invoice 42", "late fee on invoice 42"])
    assert np.allclose(a, b) and abs(float(np.linalg.norm(a)) - 1.0) < 1e-6
    assert not np.allclose(a, e.embed(["office chairs"])[0])
