"""Calling a plugin hook under a deadline (N1, O4).

A hook that outlives its deadline or raises is an infrastructure failure. The failure names the
exception's type and never its text, because a plugin's message may carry confidential data.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Final

from clo.core.operation_error import OperationError
from clo.models.caller import Stage

DESCRIBE_DEADLINE_SECONDS: Final = 60.0
EXECUTE_DEADLINE_SECONDS: Final = 900.0
OBSERVE_DEADLINE_SECONDS: Final = 300.0
ANALYZE_DEADLINE_SECONDS: Final = 300.0


def call_hook[T](
    hook: str,
    fn: Callable[[], T],
    *,
    deadline_seconds: float,
    stage: Stage,
    cancel: Callable[[], object] | None = None,
    accepts: Callable[[object], bool] | None = None,
) -> T:
    """Run ``fn`` in a worker thread and return its value within ``deadline_seconds``.

    A lapsed deadline abandons the thread, calls ``cancel`` best effort without awaiting it, and
    raises ``DEADLINE_EXCEEDED``. An exception raises ``INFRASTRUCTURE_UNAVAILABLE`` naming only
    the exception type. A value ``accepts`` refuses raises the same code naming the hook and the
    returned type, never the value.
    """
    outcome: list[T] = []
    failure: list[BaseException] = []

    def work() -> None:
        try:
            outcome.append(fn())
        except BaseException as exc:
            failure.append(exc)

    worker = threading.Thread(target=work, name=f"clo-hook-{hook}", daemon=True)
    worker.start()
    worker.join(deadline_seconds)

    if worker.is_alive():
        if cancel is not None:
            threading.Thread(target=_cancel_quietly, args=(cancel,), daemon=True).start()
        raise OperationError(
            "DEADLINE_EXCEEDED",
            stage,
            f"The plugin hook {hook} did not finish within {deadline_seconds:g} seconds.",
            "Check the plugin's execution environment, or reduce the work the hook does.",
            {"hook": hook, "deadline_seconds": deadline_seconds},
        )
    if failure:
        raise OperationError(
            "INFRASTRUCTURE_UNAVAILABLE",
            stage,
            f"The plugin hook {hook} raised {type(failure[0]).__name__}.",
            "Check the plugin's own logs for the cause.",
            {"hook": hook, "exception_type": type(failure[0]).__name__},
        )
    if accepts is not None and not accepts(outcome[0]):
        returned = type(outcome[0]).__name__
        raise OperationError(
            "INFRASTRUCTURE_UNAVAILABLE",
            stage,
            f"The plugin hook {hook} returned a {returned}, which is not the value it must return.",
            "Repair the plugin's hook so that it returns the value the plugin contract names.",
            {"hook": hook, "returned_type": returned},
        )
    return outcome[0]


def _cancel_quietly(cancel: Callable[[], object]) -> None:
    try:
        cancel()
    except Exception:
        return
