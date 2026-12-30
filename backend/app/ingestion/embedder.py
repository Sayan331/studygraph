"""Ingestion helpers for embedder."""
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
        ...


def to_pgvector(vector: list[float]) -> str:
    return "[" + ",".join(f"{x:.7g}" for x in vector) + "]"


# Keep the model cache outside the temporary directory.
DEFAULT_CACHE_DIR = Path(__file__).resolve().parents[2] / ".cache" / "fastembed"


class FastEmbedder:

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
            from fastembed import TextEmbedding   # Load the heavy embedding dependencies only when needed.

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

    def __init__(self, dimensions: int = 384) -> None:
        self.dimensions = dimensions
        self.calls = 0

    def _word_vector(self, word: str) -> list[float]:
        digest = hashlib.sha256(word.encode()).digest()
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
