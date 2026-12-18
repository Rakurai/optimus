from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class RuntimeConfig(BaseModel):
    type: str
    entrypoint: str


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
    runtime: RuntimeConfig | None = None
    surface: list[SurfaceEntry] = Field(default_factory=list)
    secrets: SecretsConfig = Field(default_factory=SecretsConfig)
    platform: str | None = None
    platform_config: dict[str, Any] | None = None
