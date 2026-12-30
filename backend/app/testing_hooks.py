"""Inject switchable failures for tests."""
import logging
import os

from app.llm.gateway import LLMError

log = logging.getLogger("studygraph.testing")
_failures_so_far: dict[int, int] = {}


def maybe_fail_module(position: int) -> None:
    spec = os.environ.get("STUDYGRAPH_TEST_FAIL_MODULE", "").strip()
    if not spec:
        return
    try:
        target, times = (int(part) for part in spec.split(":"))
    except ValueError:
        log.warning("STUDYGRAPH_TEST_FAIL_MODULE must look like 3:2; ignoring %r", spec)
        return
    if position == target and _failures_so_far.get(position, 0) < times:
        _failures_so_far[position] = _failures_so_far.get(position, 0) + 1
        log.warning("TEST HOOK: failing module %d on purpose (%d of %d)", position, _failures_so_far[position], times)
        raise LLMError("Injected test failure (STUDYGRAPH_TEST_FAIL_MODULE).", "unavailable")
