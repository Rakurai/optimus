"""A platform with the two hooks the conversation reads, loaded through ``manifest.platform``.

Its fragment takes no argument and its Check returns two objections in one round, so a test can
see that the opening turn needs no role and that a round counts once however many objections it
carries.
"""

from __future__ import annotations

from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.models.conversation import CheckContext, ProposerCheckObjection

FRAGMENT = "PLATFORM-FRAGMENT-SENTINEL"
FIRST = "FIRST-OBJECTION-SENTINEL: remove the TODO"
SECOND = "SECOND-OBJECTION-SENTINEL: keep the file small"


class GroupedObjectionsAdapter(CLISubprocessAdapter):
    def prompt_fragment(self) -> str:
        return FRAGMENT

    def check(self, diff: str, context: CheckContext) -> list[ProposerCheckObjection]:  # noqa: ARG002
        if "TODO" not in diff:
            return []
        return [
            ProposerCheckObjection(severity="high", message=FIRST),
            ProposerCheckObjection(severity="medium", message=SECOND),
        ]
