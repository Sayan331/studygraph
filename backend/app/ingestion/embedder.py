"""
embedder.py - turns text into 384-number vectors so that "similar meaning" becomes "close together".

Why this file exists:
- Retrieval (which transcript chunk teaches which concept) compares meaning, not words. We use one fixed model
  everywhere, BAAI/bge-small-en-v1.5 through fastembed (ONNX, no PyTorch), because every vector in the shared
  cache must come from the same model. The database columns are vector(384).
- `FastEmbedder` is the real thing. `FakeEmbedder` makes deterministic fake vectors from the words of a text,
  so the rest of the pipeline can be tested without downloading or running a model.

Things a beginner may find surprising:
- The model (~130 MB) is downloaded the first time it is used and then kept in a cache folder. Loading it is
  slow and takes memory, so it loads lazily (on first use), once.
- Embedding is CPU work that would freeze the async server, so `embed` hands it to a worker thread.
- Vectors are normalised to length 1, so cosine similarity is just a dot product.
"""
import asyncio
import hashlib
import math
import os
import re
from pathlib import Path
from typing import Protocol

from app.limits import get_limits


class Embedder(Protocol):
    dimensions: int

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """One vector per text, in the same order."""
        ...


def to_pgvector(vector: list[float]) -> str:
    """The text form Postgres accepts for a vector column: '[0.1,0.2,...]' (used with a SQL cast to vector)."""
    return "[" + ",".join(f"{x:.7g}" for x in vector) + "]"


# fastembed's default cache is the system temp folder, which can be wiped. Keep the model next to the backend
# (backend/.cache is git-ignored), or wherever FASTEMBED_CACHE_PATH points (a Docker image bakes it in).
DEFAULT_CACHE_DIR = Path(__file__).resolve().parents[2] / ".cache" / "fastembed"


class FastEmbedder:
    """BAAI/bge-small-en-v1.5 on ONNX Runtime via fastembed.

    Note: fastembed serves the *quantized* ONNX build of this model (Qdrant/bge-small-en-v1.5-onnx-Q, ~66 MB).
    That is the model every stored vector must come from; changing it means re-embedding everything.
    """

    def __init__(self, threads: int | None = None, cache_dir: str | Path | None = None) -> None:
        limits = get_limits().embedding
        self.model_name = limits.model
        self.dimensions = limits.dimensions
        self.batch_size = limits.batch_size
        self.threads = threads
        self.cache_dir = str(cache_dir or os.environ.get("FASTEMBED_CACHE_PATH") or DEFAULT_CACHE_DIR)
        self._model = None

    def _load(self):
        if self._model is None:
            from fastembed import TextEmbedding   # imported late: it pulls in onnxruntime and numpy

            self._model = TextEmbedding(model_name=self.model_name, threads=self.threads, cache_dir=self.cache_dir)
        return self._model

    def embed_sync(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors = [v.tolist() for v in self._load().embed(texts, batch_size=self.batch_size)]
        if any(len(v) != self.dimensions for v in vectors):
            raise ValueError(f"The model returned vectors that are not {self.dimensions}-dimensional.")
        return vectors

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return await asyncio.to_thread(self.embed_sync, texts)


_WORD = re.compile(r"[a-z0-9]+")


class FakeEmbedder:
    """Deterministic stand-in: each word adds a fixed pseudo-random direction, so texts that share words end up
    close together and unrelated texts end up far apart. Good enough to test retrieval logic, not meaning."""

    def __init__(self, dimensions: int = 384) -> None:
        self.dimensions = dimensions
        self.calls = 0           # how many embed() calls were made (tests check caching with this)

    def _word_vector(self, word: str) -> list[float]:
        digest = hashlib.sha256(word.encode()).digest()
        # expand the 32-byte digest to `dimensions` numbers in [-1, 1]
        stream = (digest * (self.dimensions // len(digest) + 1))[: self.dimensions]
        return [(b - 127.5) / 127.5 for b in stream]

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        out = []
        for text in texts:
            total = [0.0] * self.dimensions
            for word in _WORD.findall(text.lower()) or ["<empty>"]:
                for i, x in enumerate(self._word_vector(word)):
                    total[i] += x
            norm = math.sqrt(sum(x * x for x in total)) or 1.0
            out.append([x / norm for x in total])
        return out
