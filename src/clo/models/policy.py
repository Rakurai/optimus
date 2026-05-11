from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field


class Direction(str, Enum):
    maximize = "maximize"
    minimize = "minimize"


class PromotionMode(str, Enum):
    constrained_objective = "constrained_objective"
    threshold = "threshold"
    weighted_score = "weighted_score"


class ObjectiveConfig(BaseModel):
    primary_metric: str
    direction: Direction = Direction.maximize


class SurfaceConstraints(BaseModel):
    allowed_ids: list[str] | None = None
    allowed_kinds: list[str] | None = None


class PromotionConfig(BaseModel):
    mode: PromotionMode = PromotionMode.constrained_objective
    min_improvement: float = 0.01
    constraints: dict[str, float] = Field(default_factory=dict)
    reject_if_critical_field_regresses: bool = True
    thresholds: dict[str, float] = Field(default_factory=dict)
    weights: dict[str, float] = Field(default_factory=dict)


class StopConditions(BaseModel):
    max_iterations: int = 20
    target_score: float | None = None
    no_improvement_after: int | None = None
    budget_exceeded_usd: float | None = None


class SecretsPolicy(BaseModel):
    provider: str = "env"
    redact_in_logs: bool = True


class OptimizerConfig(BaseModel):
    provider: str = "openai"
    model: str = "gpt-4o"
    temperature: float = 0.2
    log_llm_content: bool = False


class Policy(BaseModel):
    objective: ObjectiveConfig
    surface_constraints: SurfaceConstraints | None = None
    promotion: PromotionConfig = Field(default_factory=PromotionConfig)
    stop_conditions: StopConditions = Field(default_factory=StopConditions)
    optimizer: OptimizerConfig = Field(default_factory=OptimizerConfig)
    secrets: SecretsPolicy = Field(default_factory=SecretsPolicy)
