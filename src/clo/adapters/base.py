from __future__ import annotations

from pathlib import Path
from typing import Protocol

from clo.models.evaluation import EvaluationResult, ExecutionConfig, ValidationError
from clo.models.manifest import Manifest


class RuntimeAdapter(Protocol):
    def validate(self, plugin_dir: Path, manifest: Manifest) -> list[ValidationError]:
        """Check plugin is structurally valid for this runtime. Returns list of errors."""
        ...

    def run_and_evaluate(
        self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig
    ) -> EvaluationResult:
        """Invoke the evaluator. Return structured metrics."""
        ...
