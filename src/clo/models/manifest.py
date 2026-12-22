from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class RuntimeConfig(BaseModel):
    type: str
    entrypoint: str


class DeclaredNames(BaseModel):
    """Environment variable names one recipient needs. Names only, never values."""

    required: list[str] = Field(default_factory=list)
    optional: list[str] = Field(default_factory=list)


class SecretsConfig(DeclaredNames):
    """Environment variable names the plugin declares, by who receives them.

    ``required`` and ``optional`` are the runner's. ``evaluator`` is the evaluator's own set.
    ``scaffold`` names what the scaffold probe receives; it may repeat a runner name, such as an
    endpoint. ``standalone_run_id`` names the variable that carries an operator-chosen run ID to a
    standalone runner; an optimization run never sets it. Any other name has one recipient.
    """

    evaluator: DeclaredNames = Field(default_factory=DeclaredNames)
    scaffold: list[str] = Field(default_factory=list)
    standalone_run_id: str | None = None


class SurfaceEntry(BaseModel):
    id: str
    kind: str
    path: str
    directory: bool = False
    description: str = ""


class Manifest(BaseModel):
    id: str
    name: str
    runtime: RuntimeConfig | None = None
    surface: list[SurfaceEntry] = Field(default_factory=list)
    secrets: SecretsConfig = Field(default_factory=SecretsConfig)
    plugin: str | None = None
    platform: str | None = None
    platform_config: dict[str, Any] | None = None
