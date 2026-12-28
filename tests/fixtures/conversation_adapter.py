"""Adapters for the conversation-loop tests, loaded through ``manifest.platform``.

:class:`ConversationAdapter` is the built-in CLI adapter plus the two hooks the conversation loop
reads (``check`` and ``prompt_fragment``). Each hook, and the evaluation result's private
``details``, carries a sentinel so a test can see which of them reached the conversation.

:class:`ContractOnlyAdapter` implements only the methods the published adapter contract lists
(``scaffold_check``, ``run``, ``has_comparable_output``, ``describe_runner_output``,
``evaluate``, ``check``, ``prompt_fragment``) and nothing else. A loop that asks it for any
other hook fails.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.models.conversation import CheckObjection
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput, ValidationError
from clo.models.manifest import Manifest

FRAGMENT = "FRAGMENT-SENTINEL-7F3A"
OBJECTION = "OBJECTION-SENTINEL: remove TODO from the candidate"
RUNNER_FAILURE = "RUNNER-FAILURE-SENTINEL"
DETAILS = "DETAILS-SENTINEL"
FEEDBACK_HEAD = "FEEDBACK-SENTINEL: the sampler step count was the main cost"
FEEDBACK_TAIL = "FEEDBACK-END-SENTINEL"
FEEDBACK = FEEDBACK_HEAD + "\nResult:\n" + "per-case note\n" * 700 + FEEDBACK_TAIL
"""Long, multi-line evaluator feedback with a section-header-like line and a marker at each end."""


class ConversationAdapter(CLISubprocessAdapter):
    def prompt_fragment(self) -> str:
        return FRAGMENT

    def check(self, diff: str, _context: object) -> list[CheckObjection]:
        if "TODO" in diff:
            return [CheckObjection(severity="high", message=OBJECTION)]
        return []

    def describe_runner_output(self, output: RunnerOutput) -> str:
        return f"{RUNNER_FAILURE}\n{super().describe_runner_output(output)}"

    def evaluate(
        self,
        output: RunnerOutput,
        plugin_dir: Path,
        manifest: Manifest,
        config: ExecutionConfig,
    ) -> EvaluationResult:
        result = super().evaluate(output, plugin_dir, manifest, config)
        return result.model_copy(update={"details": {"private": DETAILS}})


class FeedbackAdapter(ConversationAdapter):
    """The conversation adapter whose evaluation result carries :data:`FEEDBACK`."""

    def evaluate(
        self,
        output: RunnerOutput,
        plugin_dir: Path,
        manifest: Manifest,
        config: ExecutionConfig,
    ) -> EvaluationResult:
        result = super().evaluate(output, plugin_dir, manifest, config)
        return result.model_copy(update={"feedback": FEEDBACK})


class ContractOnlyAdapter:
    platform_config_schema = None
    platform_policy_schema = None

    def __init__(self) -> None:
        self._inner = CLISubprocessAdapter()

    def scaffold_check(
        self, plugin_dir: Path, manifest: Manifest, env: Mapping[str, str]
    ) -> list[ValidationError]:
        return self._inner.scaffold_check(plugin_dir, manifest, env)

    def run(self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig) -> RunnerOutput:
        return self._inner.run(plugin_dir, manifest, config)

    def has_comparable_output(self, output: RunnerOutput) -> bool:
        return self._inner.has_comparable_output(output)

    def describe_runner_output(self, output: RunnerOutput) -> str:
        return self._inner.describe_runner_output(output)

    def evaluate(
        self,
        output: RunnerOutput,
        plugin_dir: Path,
        manifest: Manifest,
        config: ExecutionConfig,
    ) -> EvaluationResult:
        return self._inner.evaluate(output, plugin_dir, manifest, config)

    def check(self, diff: str, context: object) -> list[CheckObjection]:
        return []

    def prompt_fragment(self) -> str:
        return ""
