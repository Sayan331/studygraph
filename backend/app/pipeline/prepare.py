"""Estimate the work needed to prepare a module."""
from app.db import quota_repo, repo
from app.ingestion.ledger import DbLedger, cap_for
from app.limits import Limits, get_limits
from app.pipeline.credit_guard import Spent, share_left
from app.schemas.roadmaps import PrepareEstimate


def estimate_prepare(*, steps: int, resolved: int, built: int, roadmap_credits_used: int, cycle_credits_used: int, limits: Limits,
                     share: int | None = None) -> PrepareEstimate:
    cap = limits.supadata.credits_per_roadmap
    roadmap_left = max(0, cap - roadmap_credits_used)
    cycle_cap, _ = cap_for("supadata_credits", limits)
    cycle_left = max(0, cycle_cap - cycle_credits_used)
    prepared = steps > 0 and built >= steps
    resolve_part = 0 if steps > 0 and resolved >= steps else limits.supadata.transcripts_per_roadmap
    worst_case = 0 if prepared else resolve_part + limits.gap_fill.transcripts_per_run
    return PrepareEstimate(
        steps=steps, already_prepared=prepared, max_credits=min(worst_case, roadmap_left, cycle_left, roadmap_left if share is None else share),
        roadmap_credits_left=roadmap_left, roadmap_credit_cap=cap, cycle_credits_left=cycle_left)


async def prepare_numbers(session, roadmap_id: str, module_id: str, user_id: str) -> dict[str, int]:
    from app.pipeline.resolve_store import DbResolveStore
    from app.pipeline.runner import _default_factory

    steps, resolved, built = await repo.module_progress(session, roadmap_id, module_id)
    used, module_used = await quota_repo.roadmap_credits(session, roadmap_id, module_id)
    plans = await DbResolveStore(_default_factory()).load_plans(roadmap_id, user_id)
    cycle_used = await DbLedger(_default_factory()).used("supadata_credits")
    cap = get_limits().supadata.credits_per_roadmap
    return dict(steps=steps, resolved=resolved, built=built, roadmap_credits_used=used, cycle_credits_used=cycle_used,
                share=share_left(plans, module_id, Spent(used, module_used, cap)))
