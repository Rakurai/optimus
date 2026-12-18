"""A direct Python platform that reports its own measurement outcome, loaded through
``manifest.platform``.

It keeps the built-in runner and replaces the evaluator with Python. The sampler's step count in
the measured checkout selects what it reports, so one plugin plays each outcome a typed adapter can
produce without a subprocess evaluator.
"""

from __future__ import annotations

from pathlib import Path

from clo.adapters.base_adapter import EvaluatorFailure
from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput
from clo.models.manifest import Manifest

LEAK = "adapter-secret-never-released"
"""Text of the exception the adapter raises; it must reach no log or diagnostic."""

BOOL_PRIMARY, RAISES, STRING_PRIMARY, FAILS, RUN_RAISES = 21, 22, 23, 24, 25


def _steps(plugin_dir: Path) -> int:
    for line in (plugin_dir / "surfaces" / "sampler.yaml").read_text().splitlines():
        if line.startswith("steps:"):
            return int(line.split(":")[1])
    return 0


class MeasuringAdapter(CLISubprocessAdapter):
    def run(self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig) -> RunnerOutput:
        if _steps(plugin_dir) == RUN_RAISES:
            raise RuntimeError(LEAK)
        return super().run(plugin_dir, manifest, config)

    def evaluate(
        self,
        output: RunnerOutput,
        plugin_dir: Path,
        manifest: Manifest,
        config: ExecutionConfig,
    ) -> EvaluationResult:
        steps = _steps(plugin_dir)
        if steps == BOOL_PRIMARY:
            return EvaluationResult(aggregate_metrics={"score": True, "other": 0.0})  # type: ignore[dict-item]
        if steps == STRING_PRIMARY:
            return EvaluationResult(aggregate_metrics={"score": "0.5"})  # type: ignore[dict-item]
        if steps == RAISES:
            raise RuntimeError(LEAK)
        if steps == FAILS:
            raise EvaluatorFailure("the evaluator service is unreachable")
        return super().evaluate(output, plugin_dir, manifest, config)
