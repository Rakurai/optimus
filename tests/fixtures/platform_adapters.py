"""Adapters for the platform-contract and Check-stage tests (#101), loaded through
``manifest.platform`` or a stand-in ``clo.platforms`` entry point.

The first group is shaped to be accepted or refused when the registry loads it (guidance,
required-role fragments, an obsolete precheck, intentionally empty hooks). The second group
reaches the conversation: each carries a sentinel so a test can see which hook's words arrived.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, field_validator

from clo.adapters.base_adapter import BasePlatformAdapter
from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.models.conversation import CheckContext, CheckObjection
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput, ValidationError
from clo.models.manifest import Manifest

GUIDANCE = "PLATFORM-GUIDANCE-SENTINEL-51C2"
PRIVATE_VALUE = "PRIVATE-VALUE-SENTINEL-9D41"
HIGH = "HIGH-OBJECTION-SENTINEL"
MEDIUM = "MEDIUM-OBJECTION-SENTINEL"
LOW = "LOW-OBJECTION-SENTINEL"
ARTIFACT_LEAK = "ARTIFACT-LEAK-SENTINEL"


class ConfigSchema(BaseModel):
    endpoint: str = "local"


class PolicySchema(BaseModel):
    temperature: float = 0.2


class ExecutionOnly(BasePlatformAdapter):
    """The four execution-contract methods and nothing else."""

    def scaffold_check(self, plugin_dir: Path, manifest: Manifest) -> list[ValidationError]:
        return []

    def run(self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig) -> RunnerOutput:
        return RunnerOutput()

    def has_comparable_output(self, output: RunnerOutput) -> bool:
        return True

    def evaluate(
        self, output: RunnerOutput, plugin_dir: Path, manifest: Manifest
    ) -> EvaluationResult:
        return EvaluationResult(aggregate_metrics={})


class WellFormed(ExecutionOnly):
    platform_config_schema = ConfigSchema
    platform_policy_schema = PolicySchema

    def prompt_fragment(self) -> str:
        return GUIDANCE

    def check(self, diff: str, context: CheckContext) -> list[CheckObjection]:
        return []


class IntentionallyEmpty(ExecutionOnly):
    """Declares both hooks and returns nothing from either, on purpose."""

    def prompt_fragment(self) -> str:
        return ""

    def check(self, diff: str, context: CheckContext) -> list[CheckObjection]:
        return []


class RequiredRoleFragment(ExecutionOnly):
    """A fragment hook that cannot be called without a role."""

    def prompt_fragment(self, role: str) -> str:
        return f"guidance for {role}"


class ObsoletePrecheck(ExecutionOnly):
    """Carries the retired precheck hook and inherits an empty ``check``."""

    def proposer_precheck(self, diff: str, context: CheckContext) -> list[str]:
        return ["never delivered"]


class ConfiguredCheck(CLISubprocessAdapter):
    """The built-in adapter with platform-owned settings, which its Check echoes back.

    ``platform_policy`` carries a temperature and ``platform_config`` an endpoint; the Check
    objection names both so a test sees that the platform's own settings reached it.
    """

    platform_config_schema = ConfigSchema
    platform_policy_schema = PolicySchema

    def prompt_fragment(self) -> str:
        return GUIDANCE

    def check(self, diff: str, context: CheckContext) -> list[CheckObjection]:
        if "TODO" not in diff:
            return []
        temperature = (context.policy.platform_policy or {}).get("temperature")
        endpoint = (context.manifest.platform_config or {}).get("endpoint")
        message = f"SETTINGS TEMP={temperature} ENDPOINT={endpoint}"
        return [CheckObjection(severity="high", message=message)]


class SeveritiesAdapter(CLISubprocessAdapter):
    """Objects to ``TODO`` with three severities and to ``NIT`` with a low one alone."""

    def check(self, diff: str, context: CheckContext) -> list[CheckObjection]:
        found: list[CheckObjection] = []
        if "TODO" in diff:
            found.extend(
                [
                    CheckObjection(severity="high", message=HIGH),
                    CheckObjection(severity="medium", message=MEDIUM),
                    CheckObjection(severity="low", message=LOW),
                ]
            )
        elif "NIT" in diff:
            found.append(CheckObjection(severity="low", message=LOW))
        return found


class ArtifactWatchAdapter(CLISubprocessAdapter):
    """Objects when the diff it is given carries a trace or output file the framework wrote."""

    def check(self, diff: str, context: CheckContext) -> list[CheckObjection]:
        if "clo/traces" in diff or "clo/output" in diff:
            return [CheckObjection(severity="high", message=ARTIFACT_LEAK)]
        return []


class KeywordOnlyRoleFragment(ExecutionOnly):
    """A fragment hook whose required argument is keyword-only."""

    def prompt_fragment(self, *, role: str) -> str:  # type: ignore[override]
        return f"guidance for {role}"


class TooManyCheckArguments(ExecutionOnly):
    """A Check hook that needs a third argument the platform never passes."""

    def check(self, diff: str, context: CheckContext, role: str) -> list[CheckObjection]:  # type: ignore[override]
        return []


class TooFewCheckArguments(ExecutionOnly):
    """A Check hook that cannot take the context."""

    def check(self, diff: str) -> list[CheckObjection]:  # type: ignore[override]
        return []


class NonCallableFragment(ExecutionOnly):
    prompt_fragment = "guidance"  # type: ignore[assignment]


class NonCallableCheck(ExecutionOnly):
    check = None  # type: ignore[assignment]


class VariadicHooks(ExecutionOnly):
    """Hooks that accept the platform's call through variadic parameters."""

    def prompt_fragment(self, *args: object, **kwargs: object) -> str:
        return GUIDANCE

    def check(self, *args: object, **kwargs: object) -> list[CheckObjection]:
        return []


class EchoingSchema(BaseModel):
    """Custom validators whose text carries the value they reject."""

    endpoint: str = "local"

    @field_validator("endpoint", mode="before")
    @classmethod
    def _echo(cls, value: object) -> object:
        if value != "local":
            raise ValueError(f"cannot use {value!r}")
        return value


class StrictSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    endpoint: str = "local"


class EchoingSchemaAdapter(ExecutionOnly):
    platform_config_schema = EchoingSchema
    platform_policy_schema = StrictSchema
