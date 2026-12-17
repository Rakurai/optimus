"""Adapters for the conversation-loop tests, loaded through ``manifest.platform``.

:class:`ConversationAdapter` is the built-in CLI adapter plus the two hooks the conversation loop
reads (``check`` and ``prompt_fragment``). Each hook, and the evaluation result's private
``details``, carries a sentinel so a test can see which of them reached the conversation.

:class:`ContractOnlyAdapter` implements only the methods the published adapter contract lists
(``scaffold_check``, ``run``, ``has_comparable_output``, ``describe_runner_output``,
``evaluate``, ``check``, ``prompt_fragment``) and none of the Role-era hooks. A loop that asks it
for ``context_provider``, ``role_runner``, ``post_process`` or ``proposer_*`` fails.
"""

from __future__ import annotations

from pathlib import Path

from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.models.abandon_envelope import ProposerCheckObjection
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput, ValidationError
from clo.models.manifest import Manifest

FRAGMENT = "FRAGMENT-SENTINEL-7F3A"
OBJECTION = "OBJECTION-SENTINEL: remove TODO from the candidate"
RUNNER_FAILURE = "RUNNER-FAILURE-SENTINEL"
DETAILS = "DETAILS-SENTINEL"


class ConversationAdapter(CLISubprocessAdapter):
    def prompt_fragment(self, _role: object = None) -> str:
        return FRAGMENT

    def check(self, diff: str, _context: object) -> list[ProposerCheckObjection]:
        if "TODO" in diff:
            return [ProposerCheckObjection(severity="high", message=OBJECTION)]
        return []

    def describe_runner_output(self, output: RunnerOutput) -> str:
        return f"{RUNNER_FAILURE}\n{super().describe_runner_output(output)}"

    def evaluate(
        self, output: RunnerOutput, plugin_dir: Path, manifest: Manifest
    ) -> EvaluationResult:
        result = super().evaluate(output, plugin_dir, manifest)
        return result.model_copy(update={"details": {"private": DETAILS}})


class ContractOnlyAdapter:
    platform_config_schema = None
    platform_policy_schema = None

    def __init__(self) -> None:
        self._inner = CLISubprocessAdapter()

    def scaffold_check(self, plugin_dir: Path, manifest: Manifest) -> list[ValidationError]:
        return self._inner.scaffold_check(plugin_dir, manifest)

    def run(self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig) -> RunnerOutput:
        return self._inner.run(plugin_dir, manifest, config)

    def has_comparable_output(self, output: RunnerOutput) -> bool:
        return self._inner.has_comparable_output(output)

    def describe_runner_output(self, output: RunnerOutput) -> str:
        return self._inner.describe_runner_output(output)

    def evaluate(
        self, output: RunnerOutput, plugin_dir: Path, manifest: Manifest
    ) -> EvaluationResult:
        return self._inner.evaluate(output, plugin_dir, manifest)

    def check(self, diff: str, context: object) -> list[ProposerCheckObjection]:
        return []

    def prompt_fragment(self) -> str:
        return ""
