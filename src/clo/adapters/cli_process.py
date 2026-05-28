from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from clo.models.evaluation import EvaluationResult, ExecutionConfig, ValidationError
from clo.models.manifest import Manifest


class CLIProcessAdapter:
    def validate(self, plugin_dir: Path, manifest: Manifest) -> list[ValidationError]:
        errors: list[ValidationError] = []

        if manifest.evaluation is not None:
            evaluator_path = plugin_dir / manifest.evaluation.evaluator
            if not evaluator_path.exists():
                errors.append(
                    ValidationError(
                        path=str(evaluator_path),
                        message=f"Evaluator not found: {manifest.evaluation.evaluator}",
                        category="adapter",
                    )
                )

        if manifest.runtime is not None:
            entrypoint_cmd = manifest.runtime.entrypoint.split()
            if entrypoint_cmd:
                entrypoint_file = entrypoint_cmd[-1]
                entrypoint_path = plugin_dir / entrypoint_file
                if not entrypoint_path.exists():
                    errors.append(
                        ValidationError(
                            path=str(entrypoint_path),
                            message=f"Entrypoint not found: {entrypoint_file}",
                            category="adapter",
                        )
                    )

        return errors

    def run_and_evaluate(
        self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig
    ) -> EvaluationResult:
        if manifest.evaluation is None:
            return EvaluationResult(aggregate_metrics={})

        evaluator_path = plugin_dir / manifest.evaluation.evaluator
        manifest_path = plugin_dir / "clo" / "manifest.json"
        trace_dir = config.trace_dir
        trace_dir.mkdir(parents=True, exist_ok=True)

        cmd = [
            "python",
            str(evaluator_path),
            "--plugin-dir",
            str(plugin_dir),
            "--manifest",
            str(manifest_path),
            "--policy",
            str(config.policy_path),
            "--trace-dir",
            str(trace_dir),
        ]

        env = {**os.environ, **config.env}

        timeout = config.timeout_seconds or 300
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=plugin_dir,
                env=env,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return EvaluationResult(aggregate_metrics={})

        if result.returncode != 0:
            return EvaluationResult(aggregate_metrics={})

        stdout = result.stdout.strip()
        try:
            data = json.loads(stdout)
            # Strip legacy fields that plugins may still emit
            data.pop("passed", None)
            data.pop("failure_summary", None)
            data.pop("failure_modes", None)
            return EvaluationResult.model_validate(data)
        except Exception:
            return EvaluationResult(aggregate_metrics={})
