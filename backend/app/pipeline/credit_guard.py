"""
credit_guard.py - how many Supadata credits ONE module of a roadmap may still spend.

Why this file exists: the shared transcript library makes later modules cheaper, but a roadmap must still have a ceiling so one run cannot
eat the monthly cycle (`supadata.credits_per_roadmap`, limits.yaml), and that ceiling must be divided so the first modules prepared cannot
take all of it (algorithms/fair_share.py). Every purchase is written onto its job row as it happens (ingestion/ledger.py), so the job rows
are the whole truth, including jobs that failed, were killed or are still running. The ledger checks the roadmap cap again inside each
purchase; the share is kept here.
"""
from dataclasses import dataclass
from typing import Protocol

from app.algorithms.fair_share import module_share
from app.limits import get_limits


class ModuleSize(Protocol):
    module_id: str
    size: int                 # concepts in the module
    prepared: bool            # its path has been built


@dataclass(frozen=True)
class Spent:
    roadmap: int              # credits recorded on all of the roadmap's jobs
    module: int               # of which bought for the module asked about
    cap: int | None = None    # this roadmap's ceiling; None = the usual one


def share_left(plans: list[ModuleSize], module_id: str, spent: Spent, cap: int | None = None) -> int:
    cap = spent.cap if cap is None else cap
    cap = get_limits().supadata.credits_per_roadmap if cap is None else cap
    target = next((p for p in plans if p.module_id == module_id), None)
    if target is None:
        return 0
    return module_share(cap=cap, roadmap_spent=spent.roadmap, module_spent=spent.module, module_concepts=target.size,
                        other_unprepared=[p.size for p in plans if p.module_id != module_id and not p.prepared])
