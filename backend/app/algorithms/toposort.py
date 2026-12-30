"""Order topics by prerequisite edges."""
import heapq
from collections.abc import Callable, Iterable, Sequence


class CycleError(ValueError):
    """Raised when prerequisite edges contain a cycle."""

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
    """Return one cycle path, or None if the graph has none."""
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
            if child is None:
                state[node] = DONE
                stack.pop()
            elif state[child] == ON_PATH:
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
    edges = list(edges)
    graph = _build(nodes, edges)
    waiting_on = dict.fromkeys(graph, 0)
    for _, target in edges:
        waiting_on[target] += 1

    key = priority or (lambda n: ())
    ready = [(key(n), n) for n in graph if waiting_on[n] == 0]
    heapq.heapify(ready)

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