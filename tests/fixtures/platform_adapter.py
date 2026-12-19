"""A platform with the two hooks the conversation reads, loaded through ``manifest.platform``.

Its fragment takes no argument and its Check returns two objections in one round, so a test can
see that the opening turn needs no role and that a round counts once however many objections it
carries.
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.models.conversation import CheckContext, CheckObjection
from clo.models.evaluation import ExecutionConfig, RunnerOutput
from clo.models.manifest import Manifest

FRAGMENT = "PLATFORM-FRAGMENT-SENTINEL"
FIRST = "FIRST-OBJECTION-SENTINEL: remove the TODO"
SECOND = "SECOND-OBJECTION-SENTINEL: keep the file small"


class CountingCheckAdapter(CLISubprocessAdapter):
    """Counts the diffs its Check was asked about (the adapter loads in the test's process)."""

    checked: ClassVar[list[str]] = []

    def check(self, diff: str, context: CheckContext) -> list[CheckObjection]:  # noqa: ARG002
        self.checked.append(diff)
        return []


class GroupedObjectionsAdapter(CLISubprocessAdapter):
    def prompt_fragment(self) -> str:
        return FRAGMENT

    def check(self, diff: str, context: CheckContext) -> list[CheckObjection]:  # noqa: ARG002
        if "TODO" not in diff:
            return []
        return [
            CheckObjection(severity="high", message=FIRST),
            CheckObjection(severity="medium", message=SECOND),
        ]
