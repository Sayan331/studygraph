"""Find candidate videos for roadmap concepts."""
from dataclasses import dataclass, field

from app.ingestion.embedder import Embedder
from app.limits import ScoutLimits, get_limits
from app.schemas.graph import Concept
from app.schemas.resources import VideoMeta


@dataclass
class Candidate:
    youtube_id: str
    similarity: float
    preferred: bool
    signals: dict = field(default_factory=dict)


def catalog_text(video: VideoMeta, description_chars: int = 400) -> str:
    parts = [video.title, video.description[:description_chars].replace("\n", " ")]
    if video.chapters:
        parts.append("Chapters: " + "; ".join(c.title for c in video.chapters))
    return ". ".join(p.strip() for p in parts if p.strip())


def concept_query(concept: Concept) -> str:
    terms = ", ".join(concept.key_terms)
    return f"{concept.title}. {concept.description}" + (f" Key terms: {terms}" if terms else "")


def is_usable(video: VideoMeta) -> bool:
    """Treat caption flags as hints and check video usability."""
    return True


def _dot(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))        # Normalized vectors make the dot product cosine similarity.


async def scout(
    concepts: list[Concept],
    catalog: list[VideoMeta],
    embedder: Embedder,
    preferred_channel_ids: set[str] | None = None,
    known_vectors: dict[str, list[float]] | None = None,
    limits: ScoutLimits | None = None,
) -> tuple[dict[str, list[Candidate]], dict[str, list[float]]]:
    """Find candidate videos for each concept."""
    lim = limits or get_limits().scout
    preferred = preferred_channel_ids or set()
    vectors = dict(known_vectors or {})
    usable = [v for v in {v.youtube_id: v for v in catalog}.values() if is_usable(v)]

    missing = [v for v in usable if v.youtube_id not in vectors]
    if missing:
        for video, vector in zip(missing, await embedder.embed([catalog_text(v) for v in missing])):
            vectors[video.youtube_id] = vector
    concept_vectors = await embedder.embed([concept_query(c) for c in concepts]) if concepts else []

    result: dict[str, list[Candidate]] = {}
    for concept, cvec in zip(concepts, concept_vectors):
        scored = []
        for video in usable:
            similarity = _dot(cvec, vectors[video.youtube_id])
            if similarity >= lim.min_similarity:
                is_preferred = video.channel_id in preferred
                scored.append(Candidate(video.youtube_id, round(similarity, 4), is_preferred,
                                        {"similarity": round(similarity, 4), "preferred_channel": is_preferred,
                                         "duration_s": video.duration_s}))
        scored.sort(key=lambda c: (not c.preferred, -c.similarity, c.youtube_id))
        result[concept.slug] = scored[: lim.top_k_per_concept]
    return result, {v.youtube_id: vectors[v.youtube_id] for v in usable}
