from __future__ import annotations

from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, Field, PositiveInt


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
    # Minimum primary-metric delta for an iteration to count as an improvement when computing the
    # stall count. ``None`` means any strict improvement resets the stall.
    improvement_epsilon: float | None = None
    repair_attempts_cap: int = 3
    check_retry_cap: int = 2
    max_abandoned_iterations: int | None = 5


class OptimizerConfig(BaseModel):
    base_url: str | None = None
    model: str | None = None
    api_key_env: str = "ANTHROPIC_API_KEY"
    config_dir: Path | None = None
    endpoint_name: str = "default"
    turn_max_turns: PositiveInt = 30
    turn_deadline_seconds: PositiveInt = 900
    max_response_tokens: PositiveInt = 8000


class Policy(BaseModel):
    objective: ObjectiveConfig
    surface_constraints: SurfaceConstraints | None = None
    stop_conditions: StopConditions = Field(default_factory=StopConditions)
    optimizer: OptimizerConfig = Field(default_factory=OptimizerConfig)
    platform_policy: dict[str, object] | None = None
