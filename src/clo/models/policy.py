from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field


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
    budget_exceeded_usd: float | None = None


class SecretsPolicy(BaseModel):
    provider: str = "env"
    redact_in_logs: bool = True


class OptimizerConfig(BaseModel):
    deployment: str = "gpt-4o"
    temperature: float = 0.2
    log_llm_content: bool = False


class Policy(BaseModel):
    objective: ObjectiveConfig
    surface_constraints: SurfaceConstraints | None = None
    constraints: dict[str, float] = Field(default_factory=dict)
    stop_conditions: StopConditions = Field(default_factory=StopConditions)
    optimizer: OptimizerConfig = Field(default_factory=OptimizerConfig)
    secrets: SecretsPolicy = Field(default_factory=SecretsPolicy)
