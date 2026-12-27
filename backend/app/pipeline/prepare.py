"""
prepare.py - the estimate shown before "Prepare this module".

Why this file exists: a learner opening a module that has no resources yet should see, BEFORE pressing the button, the most Supadata credits the
preparation can spend (this module's share of the roadmap's credits, algorithms/fair_share.py) and what is left of the roadmap budget
(`supadata.credits_per_roadmap`) and of the monthly cycle. The number is an upper bound computed in code from the limits file (LLMs judge, code computes): cached transcripts cost nothing, so the real spend is often 0.
"""
from app.db import quota_repo, repo
from app.ingestion.ledger import DbLedger, cap_for, roadmap_credit_cap
from app.limits import Limits, get_limits
from app.pipeline.credit_guard import Spent, share_left
from app.schemas.roadmaps import PrepareEstimate


def estimate_prepare(*, steps: int, resolved: int, built: int, roadmap_credits_used: int, cycle_credits_used: int, limits: Limits,
                     share: int | None = None, cap: int | None = None) -> PrepareEstimate:
    cap = limits.supadata.credits_per_roadmap if cap is None else cap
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
    """The measured inputs of `estimate_prepare` for one module (database reads only)."""
    from app.pipeline.resolve_store import DbResolveStore
    from app.pipeline.runner import _default_factory

    steps, resolved, built = await repo.module_progress(session, roadmap_id, module_id)
    used, module_used = await quota_repo.roadmap_credits(session, roadmap_id, module_id)
    plans = await DbResolveStore(_default_factory()).load_plans(roadmap_id, user_id)
    cycle_used = await DbLedger(_default_factory()).used("supadata_credits")
    cap = roadmap_credit_cap(get_limits(), await quota_repo.subjects_of_roadmap(session, roadmap_id))
    return dict(steps=steps, resolved=resolved, built=built, roadmap_credits_used=used, cycle_credits_used=cycle_used, cap=cap,
                share=share_left(plans, module_id, Spent(used, module_used, cap)))
