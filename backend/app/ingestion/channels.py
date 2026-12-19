"""
channels.py - the curated seed channels (config/channels.yaml) and how a roadmap picks from them.

Why this file exists:
- Which channels to look at is a decision made with data, not by a model. The seed list says which
  domains each verified channel covers; a roadmap's topics select the channels; the learner's own preferred channels
  (intake.preferred_channels) always rank first and are added even if they are not in the seed list.
- Pure functions, easy to test.
"""
import re
from pathlib import Path

import yaml
from pydantic import BaseModel

CHANNELS_PATH = Path(__file__).resolve().parents[2] / "config" / "channels.yaml"

# topic words that mean "this roadmap needs channels tagged with that domain"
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
    """Which seed domains a roadmap's topics point to, by whole-word keyword match."""
    text = " ".join(_words(t) for t in topics)
    return {d for d, words in DOMAIN_KEYWORDS.items() if any(f" {w} " in text for w in words)}


def select_channels(topics: list[str], seeds: list[SeedChannel]) -> list[SeedChannel]:
    """Seed channels tagged with a matching domain. No match -> every seed (better broad than empty)."""
    wanted = domains_for_topics(topics)
    chosen = [c for c in seeds if wanted & set(c.domains)]
    return chosen or list(seeds)


def fallback_channels(topics: list[str], seeds: list[SeedChannel]) -> list[SeedChannel]:
    """Second tier ( as changed 19 Dec): for a RAG-type topic, the broader `ai-ml` channels that are not already in the
    first tier. They are only looked at for concepts the first tier could not match. Other topics have no second tier."""
    if "rag" not in domains_for_topics(topics):
        return []
    first = {c.channel_id for c in select_channels(topics, seeds)}
    return [c for c in seeds if "ai-ml" in c.domains and c.channel_id not in first]


def match_preferred(names: list[str], seeds: list[SeedChannel]) -> tuple[list[SeedChannel], list[str]]:
    """Match the learner's preferred channels ('@handle' or a name) to seed channels without spending YouTube units.
    Returns (matched seeds, leftovers). A leftover '@handle' can be looked up by the caller (1 unit each);
    a leftover plain name cannot be resolved without a costly search and is reported as unmatched."""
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
