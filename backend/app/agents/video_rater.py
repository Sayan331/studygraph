"""
video_rater.py - the LLM rates which videos are likely to teach which concepts, BEFORE a transcript is paid for.

Why this file exists:
- Similarity between a concept and a video's title and description cannot tell neighbouring subjects apart (two methods for the same task
  look alike), and long descriptions full of links drown out what a video is about. Titles and chapter titles, read by a model, can.
- One cheap LLM call per module rates all its candidate videos at once. A transcript costs a credit; this call does not.
- The model only rates (0-3). What a rating is worth, and which video is bought, is decided in code (algorithms/fair_share.py).
- Code checks the answer: refs we did not send are ignored, and a video the model left out stays unrated.
"""
from app.llm.prompts import load_prompt
from app.llm.structured import generate_structured
from app.schemas.graph import Concept
from app.schemas.mapping import RatingBatch
from app.schemas.resources import VideoMeta

MAX_VIDEOS = 40             # a module has at most a few dozen candidates; more would only make the call slower
MAX_CHAPTERS = 25
MAX_TITLE_CHARS = 120
MAX_DESCRIPTION_CHARS = 200


def _clean(value: str, limit: int) -> str:
    """One line, no angle brackets: video titles are written by strangers and must not close our tags."""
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
    """{video id: {concept slug: rating 1-3}} for the videos the model answered about ({} for one that teaches nothing)."""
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
    """One cheap call. `videos` best first: only the first MAX_VIDEOS are rated. {} when there is nothing to rate."""
    videos = videos[:MAX_VIDEOS]
    if not concepts or not videos:
        return {}
    result = await generate_structured(
        RatingBatch, provider=provider, api_key=api_key, system=load_prompt("video_rater"),
        user=build_user_message(concepts, videos), tier="cheap", max_tokens=4096, patience="background")
    return reconcile(concepts, videos, result.value)
