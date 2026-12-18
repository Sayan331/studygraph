"""
test_toposort.py - checks the prerequisite algorithms on small graphs with known answers.

Run from backend/ with the venv active:  python -m pytest -v
Each test_ function is one check; pytest finds and runs them all.
"""
import pytest

from app.algorithms.toposort import CycleError, find_cycle, topological_order


def test_chain_is_ordered():
    # a before b before c, even though they're listed in a different order
    assert topological_order(["c", "a", "b"], [("a", "b"), ("b", "c")]) == ["a", "b", "c"]


def test_prerequisites_always_come_first():
    # diamond: a -> b, a -> c, b -> d, c -> d
    edges = [("a", "b"), ("a", "c"), ("b", "d"), ("c", "d")]
    order = topological_order(["a", "b", "c", "d"], edges)
    for before, after in edges:
        assert order.index(before) < order.index(after)


def test_priority_breaks_ties():
    rank = {"a": 2, "b": 0, "c": 1}
    assert topological_order(["a", "b", "c"], [], priority=lambda n: (rank[n],)) == ["b", "c", "a"]


def test_cycle_is_reported_with_its_path():
    with pytest.raises(CycleError) as error:
        topological_order(["a", "b", "c"], [("a", "b"), ("b", "c"), ("c", "a")])
    cycle = error.value.cycle
    assert set(cycle) == {"a", "b", "c"}
    assert cycle[0] == cycle[-1]          # a loop starts and ends at the same node


def test_no_cycle_returns_none():
    assert find_cycle(["a", "b"], [("a", "b")]) is None


def test_unknown_node_is_rejected():
    with pytest.raises(ValueError):
        topological_order(["a"], [("a", "ghost")])