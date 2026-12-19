"""
testing_hooks.py - deliberate, switchable failures for live tests of the failure paths.

Why this file exists:
- Retry/resume (and the parallel-failure handling of) only run when a provider call fails, which
  cannot be made to happen on demand. Setting an environment variable on the SERVER makes one module's
  details call fail the way an overloaded provider would, so those paths can be seen working live.
- It does nothing unless the variable is set, and only the operator of the server can set it
  (a learner cannot reach it through the API).

    STUDYGRAPH_TEST_FAIL_MODULE=3:2   -> the module at position 3 fails its first 2 details calls
                                         (the parallel attempt and its solo retry); later calls work.
The count is per server process: restart the server and it starts again.
"""
import logging
import os

from app.llm.gateway import LLMError

log = logging.getLogger("studygraph.testing")
_failures_so_far: dict[int, int] = {}


def maybe_fail_module(position: int) -> None:
    """Raise a fake provider-overload error if the environment variable asks for it."""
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
