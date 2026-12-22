"""
test_credit_guard.py - one roadmap may spend at most `supadata.credits_per_roadmap` credits over ALL its jobs, divided between its modules.
"""
from dataclasses import dataclass

from app.limits import get_limits
from app.pipeline.credit_guard import Spent, share_left


@dataclass
class Plan:
    module_id: str
    size: int
    prepared: bool = False


def test_the_cap_comes_from_the_limits_file_by_default():
    assert get_limits().supadata.credits_per_roadmap == 12
    assert share_left([Plan("a", 4)], "a", Spent(0, 0)) == 12


def test_only_modules_not_yet_prepared_compete_with_the_module_asked_about():
    plans = [Plan("a", 4), Plan("b", 4), Plan("c", 4, prepared=True)]
    assert share_left(plans, "a", Spent(0, 0)) == 6                  # 12 shared by a and b
    assert share_left(plans, "c", Spent(0, 0)) == 4                  # a prepared module asking again shares with both unprepared ones


def test_an_unknown_module_gets_nothing():
    assert share_left([Plan("a", 4)], "zzz", Spent(0, 0)) == 0
