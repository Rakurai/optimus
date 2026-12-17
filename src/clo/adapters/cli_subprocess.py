"""Built-in concrete adapter for the two-script CLI-subprocess plugin contract.

:class:`CLISubprocessAdapter` runs plugins shaped like the layout
``clo scaffold`` generates: a ``clo/runner.py`` that emits a
:class:`~clo.models.evaluation.RunnerOutput` envelope and a ``clo/evaluator.py``
that scores it. Both are invoked as subprocesses; the subprocess plumbing
lives directly on this adapter.

The registry resolves to this adapter when ``manifest.platform`` is unset.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from clo.adapters.base_adapter import BasePlatformAdapter, format_runner_stream
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput, ValidationError
from clo.models.manifest import Manifest

CLAIM_MARKER = ".clo-claimed"
"""Created exclusively in an output location to claim it; a second claim is refused. A wrapping
adapter may have created the directory already, so the directory itself is not the claim."""


class CLISubprocessAdapter(BasePlatformAdapter):
    """Two-script plugin contract: ``clo/runner.py`` + ``clo/evaluator.py``."""

    def has_comparable_output(self, output: RunnerOutput) -> bool:
        # CLI-subprocess shape: process exit code is the comparability signal.
        return output.exit_code == 0

    def describe_runner_output(self, output: RunnerOutput) -> str:
        # CLI-subprocess shape: surface the exit code alongside the streams.
        return (
            f"  exit_code: {output.exit_code}\n"
            f"  stdout: {format_runner_stream(output.stdout)}\n"
            f"  stderr: {format_runner_stream(output.stderr)}"
        )

    def scaffold_check(self, plugin_dir: Path, manifest: Manifest) -> list[ValidationError]:
        errors: list[ValidationError] = []

        # Check for runner.py first (new two-script contract), fall back to evaluator.py
        runner_path = plugin_dir / "clo" / "runner.py"
        if not runner_path.exists() and manifest.evaluation is not None:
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

    def run(self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig) -> RunnerOutput:
        runner_path = plugin_dir / "clo" / "runner.py"
        if runner_path.exists():
            return self._run_runner_script(plugin_dir, config)

        # Plugin has only evaluator.py: run combined and stash result for evaluate()
        result = self.run_and_evaluate(plugin_dir, manifest, config)
        return RunnerOutput(
            exit_code=0,
            stdout="",
            stderr="",
            artifacts={"_eval_result": result.model_dump_json()},
        )

    def evaluate(
        self,
        output: RunnerOutput,
        plugin_dir: Path,
        manifest: Manifest,  # noqa: ARG002 -- required by PlatformAdapter Protocol
    ) -> EvaluationResult:
        # New two-script path: invoke clo/evaluator.py with runner output as stdin.
        evaluator_path = plugin_dir / "clo" / "evaluator.py"
        runner_path = plugin_dir / "clo" / "runner.py"
        if runner_path.exists() and evaluator_path.exists():
            return self._run_evaluator_script(output, plugin_dir)

        # Evaluator-only plugin: the result was stashed in artifacts by run()
        raw = output.artifacts.get("_eval_result")
        if raw:
            return EvaluationResult.model_validate_json(raw)
        return EvaluationResult(aggregate_metrics={})

    # --- subprocess plumbing -----------------------------------------------

    def _run_runner_script(self, plugin_dir: Path, config: ExecutionConfig) -> RunnerOutput:
        """Execute clo/runner.py and return its raw output."""
        runner_path = plugin_dir / "clo" / "runner.py"
        if not runner_path.exists():
            return RunnerOutput(exit_code=1, stderr="runner.py not found")

        manifest_path = plugin_dir / "clo" / "manifest.json"
        trace_dir = config.trace_dir
        trace_dir.mkdir(parents=True, exist_ok=True)

        output_dir = config.output_dir
        if output_dir is not None:
            output_dir.mkdir(parents=True, exist_ok=True)
            try:
                (output_dir / CLAIM_MARKER).touch(exist_ok=False)
            except FileExistsError:
                return RunnerOutput(
                    exit_code=1, stderr="output location already claimed; nothing was run"
                )

        cmd = [
            "python",
            str(runner_path),
            "--plugin-dir",
            str(plugin_dir),
            "--manifest",
            str(manifest_path),
            "--policy",
            str(config.policy_path),
            "--trace-dir",
            str(trace_dir),
        ]
        if output_dir is not None:
            cmd += ["--output-dir", str(output_dir)]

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
            return RunnerOutput(exit_code=1, stderr=f"runner.py timed out after {timeout}s")

        return RunnerOutput(
            exit_code=result.returncode,
            stdout=result.stdout,
            stderr=result.stderr,
        )

    def _run_evaluator_script(self, output: RunnerOutput, plugin_dir: Path) -> EvaluationResult:
        """Execute clo/evaluator.py with the runner output as stdin."""
        if output.exit_code != 0:
            return EvaluationResult(aggregate_metrics={})

        evaluator_path = plugin_dir / "clo" / "evaluator.py"
        if not evaluator_path.exists():
            return EvaluationResult(aggregate_metrics={})

        manifest_path = plugin_dir / "clo" / "manifest.json"

        cmd = [
            "python",
            str(evaluator_path),
            "--plugin-dir",
            str(plugin_dir),
            "--manifest",
            str(manifest_path),
        ]

        try:
            result = subprocess.run(
                cmd,
                input=output.stdout,
                capture_output=True,
                text=True,
                timeout=300,
                cwd=plugin_dir,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return EvaluationResult(aggregate_metrics={})

        if result.returncode != 0:
            return EvaluationResult(aggregate_metrics={})

        stdout = result.stdout.strip()
        try:
            data = json.loads(stdout)
            data.pop("passed", None)
            data.pop("failure_summary", None)
            data.pop("failure_modes", None)
            return EvaluationResult.model_validate(data)
        except Exception:
            return EvaluationResult(aggregate_metrics={})

    def run_and_evaluate(
        self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig
    ) -> EvaluationResult:
        """Combined run-and-evaluate path for plugins that ship only ``evaluator.py``."""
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
            data.pop("passed", None)
            data.pop("failure_summary", None)
            data.pop("failure_modes", None)
            return EvaluationResult.model_validate(data)
        except Exception:
            return EvaluationResult(aggregate_metrics={})
