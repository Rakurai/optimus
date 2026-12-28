"""A direct Python platform that reports its own measurement outcome, loaded through
``manifest.platform``.

It keeps the built-in runner and replaces the evaluator with Python. The sampler's step count in
the measured checkout selects what it reports, so one plugin plays each outcome a typed adapter can
produce without a subprocess evaluator.
"""

from __future__ import annotations

import os
from pathlib import Path

from clo.adapters.base_adapter import EvaluatorFailure
from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput
from clo.models.manifest import Manifest

RAISED_TEXT = "adapter-failure-text-reported"
"""Text of the exception the adapter raises; the operator needs it, so it is reported."""

PAD = "p" * 480
"""Puts the credential across the 500-character bound, so a cut before masking leaves a prefix."""

BOOL_PRIMARY, RAISES, KEY_RAISES, FAILS, RUN_RAISES, RUN_KEY_RAISES = 21, 22, 23, 24, 25, 26


def _steps(plugin_dir: Path) -> int:
    for line in (plugin_dir / "surfaces" / "sampler.yaml").read_text().splitlines():
        if line.startswith("steps:"):
            return int(line.split(":")[1])
    return 0


class MeasuringAdapter(CLISubprocessAdapter):
    def run(self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig) -> RunnerOutput:
        steps = _steps(plugin_dir)
        if steps == RUN_RAISES:
            raise RuntimeError(RAISED_TEXT)
        if steps == RUN_KEY_RAISES:
            raise RuntimeError(f"{PAD} key={os.environ['ANTHROPIC_API_KEY']}")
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
        if steps == RAISES:
            raise RuntimeError(RAISED_TEXT)
        if steps == KEY_RAISES:
            raise RuntimeError(f"{PAD} key={os.environ['ANTHROPIC_API_KEY']}")
        if steps == FAILS:
            raise EvaluatorFailure("the evaluator service is unreachable")
        return super().evaluate(output, plugin_dir, manifest, config)
