"""
smoke_path_db.py - run the path repo's real SQL (save_steps, load_path, load_module_input) against the real database and ROLL BACK.

Why this file exists: unit tests use an in-memory store; this proves the SQL itself is valid (needs migration 008). It writes a fake chosen
segment onto the first step of the sample roadmap inside a transaction that is always rolled back, then checks the row is unchanged.
It also checks that what a search saves reaches the path view.
No quota is used. Run from backend/:  python -m scripts.smoke_path_db
"""
import asyncio
import sys
from uuid import UUID

from sqlalchemy import text

from app.db import path_repo, repo
from app.db.session import SessionLocal, engine
from app.schemas.path import PathSegment
from app.settings import get_settings

ROADMAP = "b03300fa-df93-4e8b-ae31-86a673012a23"


async def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")       # a video title may hold any character
    user = get_settings().dev_user_id
    async with SessionLocal() as session:
        module_id = (await session.execute(text("select id::text from modules where roadmap_id = cast(:r as uuid) order by position limit 1"),
                                           {"r": ROADMAP})).scalar()
        module = await path_repo.load_module_input(session, ROADMAP, user, module_id)
        first, second = module.steps[0], module.steps[1]
        before = (await session.execute(text("select count(*) filter (where built_at is not null), count(*) from path_steps where roadmap_id = cast(:r as uuid)"),
                                        {"r": ROADMAP})).first()
        seg = PathSegment(youtube_id="zduSFxRajkE", start_s=154, end_s=243, score=0.9, coverage=3.0, depth="intro", clarity=3.0, summary="smoke",
                          ref="zduSFxRajkE:154-243", role="primary", shared_with=["x"])
        vetoed = seg.model_copy(update={"ref": "zduSFxRajkE:378-467", "veto_reason": "smoke veto"})
        await path_repo.save_steps(session, ROADMAP, [path_repo.SavedStep(first.concept_id, [seg, vetoed], False, "smoke why"),
                                                      path_repo.SavedStep(second.concept_id, [], True, "")])
        view = await path_repo.load_path(session, UUID(ROADMAP), user, UUID(module_id))
        step = view.steps[0]
        print("inside the transaction: shown", [s.ref for s in step.segments], "| vetoed", [(s.ref, s.veto_reason) for s in step.vetoed_segments],
              "| why:", step.why_next, "| built:", step.built, "| video:", {k: v.title[:25] for k, v in step.videos.items()})
        print("step 2: gap =", view.steps[1].gap, "built =", view.steps[1].built, "| step 3 built =", view.steps[2].built)
        # what a search saves must reach the screen, which reads another column
        article = {"kind": "article", "title": "smoke article", "url": "https://example.org/a", "summary": "smoke"}
        await repo.save_path_fallback(session, ROADMAP, second.concept_id, [article])
        await path_repo.show_found(session, ROADMAP, {second.concept_id})
        step = (await path_repo.load_path(session, UUID(ROADMAP), user, UUID(module_id))).steps[1]
        ok = [f.title for f in step.fallback] == ["smoke article"] and step.gap
        found = {"youtube_id": "zduSFxRajkE", "start_s": 154, "end_s": 243, "score": 0.9, "coverage": 3, "depth": "intro", "clarity": 3, "summary": "s"}
        await repo.save_path_segments(session, ROADMAP, second.concept_id, [found])
        await path_repo.show_found(session, ROADMAP, {second.concept_id})
        step = (await path_repo.load_path(session, UUID(ROADMAP), user, UUID(module_id))).steps[1]
        ok = ok and [s.ref for s in step.segments] == ["zduSFxRajkE:154-243"] and not step.gap and not step.fallback
        print("the path view shows what a search saved:", "ok" if ok else "FAIL")
        other = await path_repo.load_path(session, UUID(ROADMAP), "00000000-0000-0000-0000-000000000000", None)
        print("another user's view:", None if other is None else f"{len(other.steps)} steps (this roadmap is a public sample)")
        await session.rollback()
    async with SessionLocal() as session:
        after = (await session.execute(text("select count(*) filter (where built_at is not null), count(*) from path_steps where roadmap_id = cast(:r as uuid)"),
                                       {"r": ROADMAP})).first()
        print("built steps before / after rollback:", tuple(before), tuple(after), "-> unchanged" if tuple(before) == tuple(after) else "-> CHANGED!")
    await engine.dispose()


asyncio.run(main())
