from __future__ import annotations

from pydantic import BaseModel, Field


class RuntimeConfig(BaseModel):
    type: str
    entrypoint: str


class ContractsConfig(BaseModel):
    input_schema: str | None = None
    output_schema: str | None = None


class EvaluationConfig(BaseModel):
    evaluator: str


class SecretsConfig(BaseModel):
    required: list[str] = Field(default_factory=list)
    optional: list[str] = Field(default_factory=list)


class SurfaceEntry(BaseModel):
    id: str
    kind: str
    path: str
    directory: bool = False
    description: str = ""


class Manifest(BaseModel):
    id: str
    name: str
    runtime: RuntimeConfig
    contracts: ContractsConfig = Field(default_factory=ContractsConfig)
    evaluation: EvaluationConfig
    surface: list[SurfaceEntry]
    secrets: SecretsConfig = Field(default_factory=SecretsConfig)
