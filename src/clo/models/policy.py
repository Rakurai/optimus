from __future__ import annotations

import warnings
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, Field, PositiveInt, model_validator


class Direction(StrEnum):
    maximize = "maximize"
    minimize = "minimize"


class ObjectiveConfig(BaseModel):
    primary_metric: str
    direction: Direction = Direction.maximize


class SurfaceConstraints(BaseModel):
    allowed_ids: list[str] | None = None
    allowed_kinds: list[str] | None = None


class StopConditions(BaseModel):
    max_iterations: int = 20
    target_score: float | None = None
    no_improvement_after: int | None = None
    # Minimum primary-metric delta for an iteration to count as an
    # improvement when computing the stall count (issue #54). ``None`` keeps
    # the pre-existing behavior: any strict improvement resets the stall.
    improvement_epsilon: float | None = None
    repair_attempts_cap: int = 3
    proposer_check_retry_cap: int = 2
    transient_retry_cap: int = 3
    schema_retry_cap: int = 2
    max_abandoned_iterations: int | None = 5


class SecretsPolicy(BaseModel):
    provider: str = "env"
    redact_in_logs: bool = True


class OptimizerConfig(BaseModel):
    deployment: str = "gpt-4o"
    temperature: float = 0.2
    log_llm_content: bool = False
    base_url: str | None = None
    model: str | None = None
    api_key_env: str = "ANTHROPIC_API_KEY"
    config_dir: Path | None = None
    endpoint_name: str = "default"
    hosted: bool = False
    turn_max_turns: PositiveInt = 30
    turn_deadline_seconds: PositiveInt = 900


class Policy(BaseModel):
    objective: ObjectiveConfig
    surface_constraints: SurfaceConstraints | None = None
    stop_conditions: StopConditions = Field(default_factory=StopConditions)
    optimizer: OptimizerConfig = Field(default_factory=OptimizerConfig)
    secrets: SecretsPolicy = Field(default_factory=SecretsPolicy)
    platform_policy: dict[str, object] | None = None

    @model_validator(mode="before")
    @classmethod
    def _drop_deprecated_constraints(cls, data: object) -> object:
        if isinstance(data, dict) and "constraints" in data:
            warnings.warn(
                "Policy 'constraints' field is deprecated and will be removed in the next major release. "
                "The field is ignored.",
                DeprecationWarning,
                stacklevel=2,
            )
            data = {k: v for k, v in data.items() if k != "constraints"}
        return data
