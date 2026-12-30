"""Check whether a module may spend transcript credits."""
from dataclasses import dataclass
from typing import Protocol

from app.algorithms.fair_share import module_share
from app.limits import get_limits


class ModuleSize(Protocol):
    module_id: str
    size: int
    prepared: bool


@dataclass(frozen=True)
class Spent:
    roadmap: int
    module: int
    cap: int | None = None


def share_left(plans: list[ModuleSize], module_id: str, spent: Spent, cap: int | None = None) -> int:
    cap = spent.cap if cap is None else cap
    cap = get_limits().supadata.credits_per_roadmap if cap is None else cap
    target = next((p for p in plans if p.module_id == module_id), None)
    if target is None:
        return 0
    return module_share(cap=cap, roadmap_spent=spent.roadmap, module_spent=spent.module, module_concepts=target.size,
                        other_unprepared=[p.size for p in plans if p.module_id != module_id and not p.prepared])
