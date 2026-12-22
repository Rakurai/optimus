"""Calling a plugin hook under a deadline, and loading the plugin a manifest names (N1, O4).

A hook that outlives its deadline or raises is an infrastructure failure, and the failure carries
the exception's type, never its text. Optimus abandons the thread and calls ``cancel`` best effort.
"""

from __future__ import annotations

import threading

import pytest

from clo.core.operation_error import OperationError
from clo.core.plugin_hooks import call_hook
from clo.core.plugin_loader import load_plugin
from clo.models.manifest import Manifest
from clo.models.plugin import DomainPlugin
from tests.plugin_support import RecordingPlugin, ref


def test_a_hook_that_returns_in_time_gives_back_its_value() -> None:
    assert call_hook("execute", lambda: 42, deadline_seconds=5, stage="execution") == 42


def test_a_hook_that_outlives_its_deadline_is_a_deadline_failure_and_is_cancelled() -> None:
    release, cancelled = threading.Event(), threading.Event()

    with pytest.raises(OperationError) as lapsed:
        call_hook(
            "execute",
            lambda: release.wait(5),
            deadline_seconds=0.05,
            stage="execution",
            cancel=cancelled.set,
        )
    release.set()

    assert (lapsed.value.code, lapsed.value.stage) == ("DEADLINE_EXCEEDED", "execution")
    assert cancelled.wait(2)


def test_a_cancel_that_raises_does_not_replace_the_deadline_failure() -> None:
    release = threading.Event()

    def broken_cancel() -> None:
        raise ValueError("cancel failed")

    with pytest.raises(OperationError) as lapsed:
        call_hook(
            "observe",
            lambda: release.wait(5),
            deadline_seconds=0.05,
            stage="observation",
            cancel=broken_cancel,
        )
    release.set()

    assert lapsed.value.code == "DEADLINE_EXCEEDED"


def test_a_hook_exception_is_an_infrastructure_failure_that_names_only_its_type() -> None:
    def boom() -> None:
        raise RuntimeError("secret detail")

    with pytest.raises(OperationError) as raised:
        call_hook("execute", boom, deadline_seconds=5, stage="execution")

    failure = raised.value
    assert (failure.code, failure.stage) == ("INFRASTRUCTURE_UNAVAILABLE", "execution")
    assert "RuntimeError" in failure.message
    assert "secret detail" not in f"{failure.message} {failure.guidance} {failure.details}"


def test_the_plugin_a_manifest_names_is_constructed_without_arguments() -> None:
    plugin = load_plugin(Manifest(id="p", name="p", plugin=ref(RecordingPlugin)))

    assert isinstance(plugin, RecordingPlugin)
    assert isinstance(plugin, DomainPlugin)


@pytest.mark.parametrize(
    "name",
    [None, "", "no-colon", "no_such_module_for_clo_tests:Plugin", f"{__name__}:Missing", f"{__name__}:pytest"],
)
def test_a_manifest_that_does_not_name_a_loadable_plugin_is_refused(name: str | None) -> None:
    with pytest.raises(OperationError) as refused:
        load_plugin(Manifest(id="p", name="p", plugin=name))

    assert (refused.value.code, refused.value.stage) == ("PLUGIN_UNAVAILABLE", "project_state")
