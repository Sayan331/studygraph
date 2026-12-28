"""
pack.py - the routes of the prompt pack: the parts of each planned subject, one part's prompt, and taking the answer back.

Why this file exists:
- A learner who chose "my own chat writes the notes" gets a prompt per part here, built by code (no model call, no key needed), and pastes the
  answer back. The rules are in app/algorithms/pack.py; this file only reads the request, asks YouTube and the page links, and saves.
- The answer is untrusted: its size is limited while it is still arriving, it is never sent to a model, and no database transaction is held open
  while YouTube and other sites are asked.
- Two daily limits (config/limits.yaml, `pack`) are counted in the database before anything outside is asked: answers per learner, and YouTube
  checks for the whole site, so that pasted answers cannot use up the quota the rest of the site needs.

Things a beginner may find surprising:
- The body of an upload is the pasted text itself, not JSON around it (a file is read in the browser and sent the same way).
- Between reading and saving, the roadmap may be deleted: the row is locked and looked at again before anything is written.
"""
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.algorithms import pack
from app.algorithms import stages as stage_rules
from app.algorithms.curated_check import LinkResult, VideoFacts
from app.api import subjects
from app import quota
from app.api.access import require_writable
from app.api.deps import current_user_id, invited_user_id
from app.api.throttle import rate_limit
from app.db import pack_repo, stages_repo
from app.db.session import SessionLocal
from app.ingestion import safe_link
from app.ingestion.ledger import BudgetExceeded, DbLedger
from app.ingestion.youtube import YouTubeClient, YouTubeError, facts_from
from app.limits import get_limits
from app.schemas.pack import PackPart, PackProblem, PackPrompt, PackResult, PackStage, PackTopicRef, PackView
from app.settings import get_settings

NOT_CHAT = "StudyGraph writes the notes of this roadmap, so it has no prompt pack."
NO_PART = "This roadmap has no such part. Open the prompt pack again."
TOO_BIG = "That is too large. Paste or upload one part's answer at a time (at most {limit} KB)."
NOT_TEXT = "That is not a text file. Upload the answer as plain text or JSON."
EMPTY = "Paste the answer first."
NO_VIDEO_CHECK = "The videos could not be checked just now, so nothing was added. Try again later."
GONE = "Roadmap not found."
OWN_LIMIT = "You have had {limit} answers checked today, which is the daily limit."
SITE_LIMIT = "StudyGraph has used today's video checks for chat answers, for everyone."
KEPT = " Nothing was added now, and what you saved before is kept. The limit resets {when}."

router = APIRouter(prefix="/subjects/plans/{roadmap_id}/pack", tags=["subjects"], dependencies=[Depends(subjects.switched_on)])

Videos = Callable[[list[str]], Awaitable[dict[str, VideoFacts]]]
Links = Callable[[list[str]], Awaitable[dict[str, LinkResult]]]


def video_source() -> Videos:
    """What YouTube says about some videos (1 quota unit for up to 50)."""
    async def ask(ids: list[str]) -> dict[str, VideoFacts]:
        key = get_settings().youtube_api_key
        if not key:
            raise HTTPException(status_code=503, detail=NO_VIDEO_CHECK)
        try:
            items = await YouTubeClient(key, DbLedger(SessionLocal)).video_items(ids, "snippet,contentDetails,status,statistics")
        except (YouTubeError, BudgetExceeded):
            raise HTTPException(status_code=503, detail=NO_VIDEO_CHECK) from None
        return {item["id"]: facts_from(item) for item in items}
    return ask


def link_source() -> Links:
    limits = get_limits().pack

    async def open_all(urls: list[str]) -> dict[str, LinkResult]:
        return await safe_link.check_all(urls, max_redirects=limits.max_redirects, timeout=limits.link_timeout_s,
                                         total=limits.links_total_timeout_s)
    return open_all


async def _chat(session: AsyncSession, roadmap_id: UUID, user_id: str) -> dict:
    """The caller's own roadmap whose notes come from their chat; 404 if it is not theirs, 409 if StudyGraph writes it."""
    built = await subjects._built(session, roadmap_id, user_id)
    if built["analysis"].get("writer") != "chat":
        raise HTTPException(status_code=409, detail=NOT_CHAT)
    return built


def unknown_line(count: int) -> str:
    return "1 of its ids is not a topic of this roadmap" if count == 1 else f"{count} of its ids are not topics of this roadmap"


def _ref(topic: pack.Topic) -> PackTopicRef:
    return PackTopicRef(id=topic.id, title=topic.title, done=topic.written, video=bool(topic.videos))


async def _count(session: AsyncSession, roadmap_id: UUID, user_id: str, asks_youtube: bool) -> None:
    """Take one of today's places for this answer, or refuse it (429) before YouTube or any page is asked."""
    limits = get_limits().pack
    await pack_repo.lock_day(session, user_id)
    uploads, checks = await pack_repo.used_today(session, user_id)
    full = None
    if uploads >= limits.uploads_per_user_per_day:
        full = OWN_LIMIT.format(limit=limits.uploads_per_user_per_day)
    elif asks_youtube and checks >= limits.youtube_checks_per_day:
        full = SITE_LIMIT
    if full:
        wait = quota.seconds_to_utc_midnight(datetime.now(timezone.utc))
        raise quota.refusal_error(quota.Refusal(full + KEPT.format(when=quota._in(wait)), wait))
    if not await pack_repo.count_upload(session, roadmap_id, user_id, int(asks_youtube)):
        raise HTTPException(status_code=404, detail=GONE)


def _part(topics: dict[str, list[pack.Topic]], stage: str, number: int) -> tuple[list[list[pack.Topic]], list[pack.Topic]]:
    split = pack.parts(topics.get(stage, []), get_limits().pack.topics_per_part)
    if not 1 <= number <= len(split):
        raise HTTPException(status_code=404, detail=NO_PART)
    return split, split[number - 1]


@router.get("", response_model=PackView, dependencies=[Depends(rate_limit("read"))])
async def get_pack(
    roadmap_id: UUID,
    user_id: str = Depends(current_user_id),
    session: AsyncSession = Depends(subjects.ready),
) -> PackView:
    """Every planned subject with its parts and how many of their topics have notes."""
    built = await _chat(session, roadmap_id, user_id)
    limits = get_limits().pack
    building = any(j["kind"] == "build_stages" for j in await stages_repo.active_jobs(session, roadmap_id))
    topics = await pack_repo.load_topics(session, roadmap_id)
    stages = []
    for stage in built["stages"]:
        if "core" in stage["plan"]:                        # a prepared subject comes with its notes
            continue
        state = stage_rules.shown_state(stage["state"], building)
        mine = topics.get(stage["slug"], []) if state == "ready" else []
        stages.append(PackStage(
            stage=stage["slug"], title=stage["title"], state=state, topics=len(mine), written=sum(t.written for t in mine),
            parts=[PackPart(number=n, topics=[_ref(t) for t in part]) for n, part in enumerate(pack.parts(mine, limits.topics_per_part), 1)]))
    return PackView(stages=stages, topics_per_part=limits.topics_per_part, max_upload_bytes=limits.max_upload_bytes)


@router.get("/{stage}/{part}", response_model=PackPrompt, dependencies=[Depends(rate_limit("read"))])
async def get_prompt(
    roadmap_id: UUID,
    stage: str,
    part: int,
    user_id: str = Depends(current_user_id),
    session: AsyncSession = Depends(subjects.ready),
) -> PackPrompt:
    """The prompt of one part, to read and copy."""
    built = await _chat(session, roadmap_id, user_id)
    split, mine = _part(await pack_repo.load_topics(session, roadmap_id), stage, part)
    info = next(s for s in built["stages"] if s["slug"] == stage)
    row = next((r for r in built["analysis"]["subjects"] if r.get("stage") == stage), {})
    here = {t.id for t in mine}
    covered = [t.title for earlier in split[:part - 1] for t in earlier]
    covered += [title for t in mine for slug, title in t.needs if slug not in here]
    prompt = pack.build_prompt(
        subject=info["title"], number=part, total=len(split), level=row.get("level") or info.get("level"),
        goal=built["intake"].get("goal", "placement"), role=built["intake"].get("target_role", ""), row=row, topics=mine, covered=covered)
    return PackPrompt(stage=stage, part=part, parts=len(split), prompt=prompt)


async def _body(request: Request, limit: int) -> str:
    """The pasted text, refused as soon as it is larger than `limit` bytes."""
    too_big = HTTPException(status_code=413, detail=TOO_BIG.format(limit=limit // 1000))
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise too_big
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > limit:
            raise too_big
    if b"\x00" in data:
        raise HTTPException(status_code=400, detail=NOT_TEXT)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail=NOT_TEXT) from None
    if not text.strip():
        raise HTTPException(status_code=400, detail=EMPTY)
    return text


@router.post("/{stage}/{part}", response_model=PackResult, dependencies=[Depends(rate_limit("job"))])
async def upload(
    roadmap_id: UUID,
    stage: str,
    part: int,
    request: Request,
    user_id: str = Depends(invited_user_id),
    session: AsyncSession = Depends(subjects.ready),
    videos: Videos = Depends(video_source),
    links: Links = Depends(link_source),
) -> PackResult:
    """Take one answer: the good topics are saved at once; for the rest there is a message to paste back into the chat."""
    await require_writable(session, roadmap_id, user_id)
    await _chat(session, roadmap_id, user_id)
    await session.commit()                              # a slowly arriving body must not hold a database connection
    limits = get_limits().pack
    text = await _body(request, limits.max_upload_bytes)
    topics = await pack_repo.load_topics(session, roadmap_id)
    _, mine = _part(topics, stage, part)
    known = {t.id: t for stage_topics in topics.values() for t in stage_topics}

    read = pack.read_answer(text, set(known), limits.max_topics_per_upload)
    problems = dict(read.problems)
    ready = {}
    for topic_id, topic in read.topics.items():
        if why := pack.page_problem(topic.page.url) or pack.link_problem(topic):
            problems[topic_id] = [why]
        else:
            ready[topic_id] = topic
    ids = pack.video_ids(ready.values())
    await _count(session, roadmap_id, user_id, asks_youtube=bool(ids))
    await session.commit()                              # nothing is held open while YouTube and the pages are asked

    facts = await videos(ids) if ids else {}
    urls = list(dict.fromkeys(t.page.url for t in ready.values()))
    answers = await links(urls) if urls else {}

    good, hints, left_out = {}, {}, {}
    for topic_id, topic in ready.items():
        segments, without, notes = pack.check_videos(topic, facts)
        refused, hint = pack.link_verdict(answers.get(topic.page.url, LinkResult(error="timeout")))
        if refused:
            problems[topic_id] = [refused]
            continue
        good[topic_id] = (topic, segments)
        if without:
            left_out[topic_id] = without
        if notes or hint:
            hints[topic_id] = notes + ([hint] if hint else [])

    saved: dict[str, bool] = {}                         # id -> the topic has a video now
    shared: list[str] = []
    if good:
        if not await pack_repo.lock_roadmap(session, roadmap_id, user_id):
            raise HTTPException(status_code=404, detail=GONE)
        now = {t.id: t for stage_topics in (await pack_repo.load_topics(session, roadmap_id)).values() for t in stage_topics}
        for topic_id, (topic, segments) in good.items():
            if topic_id in now:
                if topic_id in left_out:
                    segments = pack.keep_stored(segments, now[topic_id].videos)
                await pack_repo.save_topic(session, roadmap_id, now[topic_id].concept_id, pack.content(topic, segments))
                now[topic_id].videos = segments
                saved[topic_id] = bool(segments)
        shared = pack.same_video_lines(now.values(), set(saved))
        await session.commit()

    order = [i for i in known if i in problems]
    listed = [PackProblem(id=i, title=known[i].title, messages=problems[i]) for i in order]
    missing = [] if read.general else [_ref(t) for t in mine if t.id not in saved and t.id not in problems and not t.written]
    without = [PackProblem(id=i, title=known[i].title, messages=left_out[i]) for i in known if i in left_out and i in saved]
    return PackResult(
        added=[PackTopicRef(id=i, title=known[i].title, done=True, video=saved[i]) for i in known if i in saved],
        problems=listed, videos_left_out=without, shared_videos=shared,
        hints=[PackProblem(id=i, title=known[i].title, messages=hints[i]) for i in known if i in hints and i in saved],
        general=read.general + ([unknown_line(len(read.unknown))] if read.unknown else []),
        fix_message=pack.fix_message(listed, read.general, read.unknown, missing, without))
