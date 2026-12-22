"""
test_fair_share.py - the arithmetic of dividing a roadmap's transcript credits between modules, and of choosing the next video.
"""
import itertools

import pytest

from app.algorithms.fair_share import choose_video, module_share

CAP = 12


def prepare_in(order, sizes, spend=lambda share: share):
    """Prepare modules one by one; each spends `spend(share)` of what it may. Returns credits bought per module."""
    bought, done = {}, set()
    for m in order:
        share = module_share(cap=CAP, roadmap_spent=sum(bought.values()), module_spent=0, module_concepts=sizes[m],
                             other_unprepared=[sizes[x] for x in sizes if x != m and x not in done])
        bought[m] = spend(share)
        done.add(m)
    return bought


@pytest.mark.parametrize("sizes", [[3, 5, 4, 4, 6, 4], [4, 5, 5, 4, 5, 4, 4], [1, 20], [7], [2] * 9])
def test_in_every_order_the_roadmap_never_passes_the_cap_and_every_module_gets_a_credit(sizes):
    sizes = dict(enumerate(sizes))
    orders = list(itertools.islice(itertools.permutations(sizes), 500)) + [tuple(reversed(list(sizes)))]
    for order in orders:
        bought = prepare_in(order, sizes)
        assert sum(bought.values()) <= CAP
        assert all(n >= 1 for n in bought.values()), (order, bought)


def test_the_share_is_proportional_to_the_concepts_and_the_last_module_gets_all_that_is_left():
    sizes = {"a": 6, "b": 3, "c": 3}
    assert prepare_in(["a", "b", "c"], sizes) == {"a": 6, "b": 3, "c": 3}
    assert prepare_in(["c", "b", "a"], sizes) == {"c": 3, "b": 3, "a": 6}


def test_what_a_module_leaves_unspent_is_divided_among_the_modules_prepared_later():
    sizes = {"a": 4, "b": 4, "c": 4}
    assert prepare_in(["a", "b", "c"], sizes) == {"a": 4, "b": 4, "c": 4}
    assert module_share(cap=CAP, roadmap_spent=1, module_spent=0, module_concepts=4, other_unprepared=[4]) == 6        # 'a' only used 1 of 4
    assert module_share(cap=CAP, roadmap_spent=1, module_spent=0, module_concepts=4, other_unprepared=[]) == 11


def test_only_two_modules_prepared_leaves_credit_for_the_others():
    sizes = dict(enumerate([4, 5, 5, 4, 5, 4, 4]))
    bought = prepare_in([0, 1], sizes)
    assert sum(bought.values()) == 4


def test_nothing_is_shared_once_the_cap_is_spent():
    for others in ([], [3, 3]):
        assert module_share(cap=CAP, roadmap_spent=CAP, module_spent=0, module_concepts=4, other_unprepared=others) == 0
        assert module_share(cap=CAP, roadmap_spent=CAP + 3, module_spent=3, module_concepts=4, other_unprepared=others) == 0


def test_a_retry_gets_the_rest_of_its_share_not_a_second_one():
    first = module_share(cap=CAP, roadmap_spent=0, module_spent=0, module_concepts=4, other_unprepared=[4, 4])
    assert first == 4
    for used in range(first + 1):
        assert module_share(cap=CAP, roadmap_spent=used, module_spent=used, module_concepts=4, other_unprepared=[4, 4]) == first - used


def test_with_fewer_credits_than_modules_each_still_gets_one_until_they_run_out():
    sizes = {m: 4 for m in range(5)}
    spent = 9                                                  # 3 credits left for 5 unprepared modules
    got = []
    for m in sizes:
        share = module_share(cap=CAP, roadmap_spent=spent, module_spent=0, module_concepts=4, other_unprepared=[4] * (4 - m))
        got.append(share)
        spent += share
    assert got == [1, 1, 1, 0, 0]


def test_the_video_covering_more_gap_concepts_wins_and_other_modules_count_for_half():
    own = {"a": {"wide": 0.8, "narrow": 0.95}, "b": {"wide": 0.8}}
    assert choose_video(own, {}, {}, {"wide", "narrow"}, 0.5) == "wide"
    own = {"a": {"x": 0.8, "y": 0.9}}
    others = {"c": {"x": 0.8}}
    assert choose_video(own, others, {}, {"x", "y"}, 0.5) == "x"          # 0.8 + 0.4 > 0.9
    assert choose_video(own, others, {}, {"x", "y"}, 0.0) == "y"


def test_a_video_that_helps_no_concept_of_this_module_is_never_bought():
    assert choose_video({"a": {"mine": 0.7}}, {"c": {"theirs": 0.99}, "d": {"theirs": 0.99}}, {}, {"mine", "theirs"}, 0.5) == "mine"
    assert choose_video({"a": {}}, {"c": {"theirs": 0.99}}, {}, {"theirs"}, 0.5) is None
    assert choose_video({"a": {"mine": 0.7}}, {}, {}, set(), 0.5) is None


def test_ties_go_to_the_shorter_video_then_the_smaller_id():
    own = {"a": {"b": 0.8, "a": 0.8, "c": 0.8}}
    assert choose_video(own, {}, {"a": 900, "b": 600, "c": 700}, {"a", "b", "c"}, 0.5) == "b"
    assert choose_video(own, {}, {"a": 600, "b": 600, "c": 600}, {"a", "b", "c"}, 0.5) == "a"
