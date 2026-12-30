"""Ingestion helpers for channels."""
import re
from pathlib import Path

import yaml
from pydantic import BaseModel

CHANNELS_PATH = Path(__file__).resolve().parents[2] / "config" / "channels.yaml"

DOMAIN_KEYWORDS: dict[str, tuple[str, ...]] = {
    "rag": ("rag", "retrieval", "vector", "embedding", "langchain", "llm", "agent"),
    "ai-ml": ("machine learning", "ml", "ai", "artificial intelligence", "deep learning", "neural", "llm",
              "data science", "nlp", "transformer", "statistics"),
}


class SeedChannel(BaseModel):
    name: str
    handle: str
    channel_id: str
    title: str
    uploads_playlist_id: str
    domains: list[str]


def load_seed_channels(path: Path = CHANNELS_PATH) -> list[SeedChannel]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return [SeedChannel.model_validate(c) for c in data.get("channels", [])]


def _words(text: str) -> str:
    return " " + re.sub(r"[^a-z0-9]+", " ", text.lower()).strip() + " "


def domains_for_topics(topics: list[str]) -> set[str]:
    text = " ".join(_words(t) for t in topics)
    return {d for d, words in DOMAIN_KEYWORDS.items() if any(f" {w} " in text for w in words)}


def select_channels(topics: list[str], seeds: list[SeedChannel]) -> list[SeedChannel]:
    wanted = domains_for_topics(topics)
    chosen = [c for c in seeds if wanted & set(c.domains)]
    return chosen or list(seeds)


def fallback_channels(topics: list[str], seeds: list[SeedChannel]) -> list[SeedChannel]:
    if "rag" not in domains_for_topics(topics):
        return []
    first = {c.channel_id for c in select_channels(topics, seeds)}
    return [c for c in seeds if "ai-ml" in c.domains and c.channel_id not in first]


def match_preferred(names: list[str], seeds: list[SeedChannel]) -> tuple[list[SeedChannel], list[str]]:
    matched, left = [], []
    for raw in names:
        key = re.sub(r"[^a-z0-9]", "", raw.lower())
        hit = next((s for s in seeds if key and key in {re.sub(r"[^a-z0-9]", "", s.handle.lower()),
                                                        re.sub(r"[^a-z0-9]", "", s.name.lower()),
                                                        re.sub(r"[^a-z0-9]", "", s.title.lower())}), None)
        if hit and hit not in matched:
            matched.append(hit)
        elif not hit:
            left.append(raw.strip())
    return matched, left
