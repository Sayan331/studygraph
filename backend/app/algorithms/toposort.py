"""
toposort.py - cycle detection and study order for prerequisite edges.

Why this file exists:
- Prerequisites must form a DAG (no loops); otherwise no valid study order exists.
- find_cycle() returns the actual loop (e.g. a -> b -> c -> a) so the LLM can be told exactly what to fix.
- topological_order() gives an order where every concept comes after its prerequisites
  (Kahn's algorithm). Ties are broken by a priority key, e.g. level first, then market demand.
Pure functions on plain strings: no LLM, no database, so they are easy to test.
Edges are (source, target) pairs meaning "learn source before target".
"""
import heapq
from collections.abc import Callable, Iterable, Sequence


class CycleError(ValueError):
    """Raised when prerequisites loop back on themselves."""

    def __init__(self, cycle: list[str]) -> None:
        self.cycle = cycle
        super().__init__("Prerequisite cycle: " + " -> ".join(cycle))


def _build(nodes: Sequence[str], edges: Iterable[tuple[str, str]]) -> dict[str, list[str]]:
    graph: dict[str, list[str]] = {n: [] for n in nodes}
    for source, target in edges:
        if source not in graph or target not in graph:
            raise ValueError(f"Edge {source} -> {target} uses an unknown node.")
        graph[source].append(target)
    return graph


def find_cycle(nodes: Sequence[str], edges: Iterable[tuple[str, str]]) -> list[str] | None:
    """Return one cycle as [a, b, c, a], or None if there is no cycle.

    Depth-first search with three colours: unvisited, on the current path, finished.
    Reaching a node that is on the current path means we have walked in a circle.
    Written with an explicit stack instead of recursion, so huge graphs can't
    hit Python's recursion limit.
    """
    graph = _build(nodes, edges)
    UNVISITED, ON_PATH, DONE = 0, 1, 2
    state = dict.fromkeys(graph, UNVISITED)

    for start in graph:
        if state[start] != UNVISITED:
            continue
        state[start] = ON_PATH
        stack = [(start, iter(graph[start]))]
        while stack:
            node, children = stack[-1]
            child = next(children, None)
            if child is None:                     # all children explored
                state[node] = DONE
                stack.pop()
            elif state[child] == ON_PATH:          # walked back onto our own path
                path = [n for n, _ in stack]
                return path[path.index(child):] + [child]
            elif state[child] == UNVISITED:
                state[child] = ON_PATH
                stack.append((child, iter(graph[child])))
    return None


def topological_order(
    nodes: Sequence[str],
    edges: Iterable[tuple[str, str]],
    priority: Callable[[str], tuple] | None = None,
) -> list[str]:
    """Order nodes so each comes after its prerequisites (Kahn's algorithm).

    priority(node) returns a sortable tuple; among nodes that are ready at the same
    time, the smallest tuple goes first. Without it, ties break alphabetically,
    so the result is always the same for the same input.
    """
    edges = list(edges)
    graph = _build(nodes, edges)
    waiting_on = dict.fromkeys(graph, 0)          # in-degree: prerequisites not yet placed
    for _, target in edges:
        waiting_on[target] += 1

    key = priority or (lambda n: ())
    ready = [(key(n), n) for n in graph if waiting_on[n] == 0]
    heapq.heapify(ready)                          # always pop the highest-priority ready node

    order: list[str] = []
    while ready:
        _, node = heapq.heappop(ready)
        order.append(node)
        for nxt in graph[node]:
            waiting_on[nxt] -= 1
            if waiting_on[nxt] == 0:
                heapq.heappush(ready, (key(nxt), nxt))

    if len(order) != len(graph):                  # leftovers can never become ready: a cycle
        raise CycleError(find_cycle(nodes, edges) or [])
    return order