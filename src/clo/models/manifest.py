from __future__ import annotations

import os
import re
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, Field

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _environment_name(name: str) -> str:
    if not _NAME.match(name):
        raise ValueError(f"'{name}' is not a valid environment variable name")
    return name


EnvironmentName = Annotated[str, AfterValidator(_environment_name)]


class RuntimeConfig(BaseModel):
    type: str
    entrypoint: str


class SecretsConfig(BaseModel):
    """Environment variable names the plugin requires. Names only, never values.

    The names are prerequisites, checked once when an operation needs them. They do not limit
    what a child process sees: children inherit the whole environment.
    """

    required: list[EnvironmentName] = Field(default_factory=list)

    def missing(self) -> list[str]:
        """The required names whose process value is unset or empty; "0" is a value."""
        return [n for n in self.required if not os.environ.get(n)]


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
