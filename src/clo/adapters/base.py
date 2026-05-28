from __future__ import annotations

from pathlib import Path
from typing import Protocol

from pydantic import BaseModel

from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput, ValidationError
from clo.models.manifest import Manifest


class PlatformAdapter(Protocol):
    platform_config_schema: type[BaseModel] | None
    platform_policy_schema: type[BaseModel] | None

    def validate(self, plugin_dir: Path, manifest: Manifest) -> list[ValidationError]: ...

    def run(
        self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig
    ) -> RunnerOutput: ...

    def evaluate(
        self, output: RunnerOutput, plugin_dir: Path, manifest: Manifest
    ) -> EvaluationResult: ...
