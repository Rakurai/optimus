from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class RuntimeConfig(BaseModel):
    type: str
    entrypoint: str


class SecretsConfig(BaseModel):
    """Environment variable names the plugin declares, by who receives them.

    ``required`` and ``optional`` go to the runner and the scaffold probe. ``evaluator`` goes to the
    evaluator alone and is never required. ``standalone_run_id`` names the variable that carries an
    operator-chosen run ID to a standalone runner; an optimization run never sets it. A name has one
    owner. Names only: values are resolved when a child launches.
    """

    required: list[str] = Field(default_factory=list)
    optional: list[str] = Field(default_factory=list)
    evaluator: list[str] = Field(default_factory=list)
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
    platform: str | None = None
    platform_config: dict[str, Any] | None = None
