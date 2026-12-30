"""Rate how well videos teach each concept."""
from app.llm.prompts import load_prompt
from app.llm.structured import generate_structured
from app.schemas.graph import Concept
from app.schemas.mapping import RatingBatch
from app.schemas.resources import VideoMeta

MAX_VIDEOS = 40
MAX_CHAPTERS = 25
MAX_TITLE_CHARS = 120
MAX_DESCRIPTION_CHARS = 200


def _clean(value: str, limit: int) -> str:
    """Keep a video title on one safe line."""
    return " ".join(value.replace("<", " ").replace(">", " ").split())[:limit]


def build_user_message(concepts: list[Concept], videos: list[VideoMeta]) -> str:
    wanted = "\n".join(f"k{i}: {_clean(c.title, MAX_TITLE_CHARS)}. {_clean(c.description, MAX_DESCRIPTION_CHARS)}"
                       for i, c in enumerate(concepts, start=1))
    listed = []
    for i, video in enumerate(videos, start=1):
        chapters = "; ".join(_clean(c.title, MAX_TITLE_CHARS) for c in video.chapters[:MAX_CHAPTERS])
        listed.append(f"<v{i}>\nTitle: {_clean(video.title, MAX_TITLE_CHARS)}" + (f"\nChapters: {chapters}" if chapters else "") + f"\n</v{i}>")
    return f"<concepts>\n{wanted}\n</concepts>\n<videos>\n" + "\n".join(listed) + "\n</videos>"


def reconcile(concepts: list[Concept], videos: list[VideoMeta], batch: RatingBatch) -> dict[str, dict[str, int]]:
    by_video = {f"v{i}": v.youtube_id for i, v in enumerate(videos, start=1)}
    by_concept = {f"k{i}": c.slug for i, c in enumerate(concepts, start=1)}
    out: dict[str, dict[str, int]] = {}
    for rated in batch.videos:
        video = by_video.get(rated.ref.strip().lower())
        if video is None:
            continue
        found = out.setdefault(video, {})
        for item in rated.teaches:
            slug = by_concept.get(item.concept.strip().lower())
            if slug is not None and item.rating > 0:
                found[slug] = max(item.rating, found.get(slug, 0))
    return out


async def rate_videos(concepts: list[Concept], videos: list[VideoMeta], *, provider: str, api_key: str) -> dict[str, dict[str, int]]:
    videos = videos[:MAX_VIDEOS]
    if not concepts or not videos:
        return {}
    result = await generate_structured(
        RatingBatch, provider=provider, api_key=api_key, system=load_prompt("video_rater"),
        user=build_user_message(concepts, videos), tier="cheap", max_tokens=4096, patience="background")
    return reconcile(concepts, videos, result.value)
