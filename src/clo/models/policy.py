from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, PositiveInt

Quantity = Annotated[int, Field(strict=True, ge=0)]
"""A granted amount of platform work: a whole number of zero or more, never a bool or a string."""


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
    hosted: bool = False
    turn_max_turns: PositiveInt = 30
    turn_deadline_seconds: PositiveInt = 900


class WorkLimits(BaseModel):
    """The most platform work one candidate may need. An omitted quantity is not limited; zero is a
    limit."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    submissions: Quantity | None = None
    replicas: Quantity | None = None
    outputs: Quantity | None = None


class SearchGrant(BaseModel):
    """What the caller allows a search candidate to do beyond its file scope, for a platform that
    names the domain effects of a change.

    The grant comes from the selected policy, which no candidate can edit. ``targets`` lists the
    domain targets a candidate may affect (an empty list allows none); ``work`` bounds what one
    candidate execution may need. An omitted field imposes no limit.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    targets: list[str] | None = None
    work: WorkLimits | None = None


class Policy(BaseModel):
    objective: ObjectiveConfig
    surface_constraints: SurfaceConstraints | None = None
    grant: SearchGrant | None = None
    stop_conditions: StopConditions = Field(default_factory=StopConditions)
    optimizer: OptimizerConfig = Field(default_factory=OptimizerConfig)
    platform_policy: dict[str, object] | None = None
