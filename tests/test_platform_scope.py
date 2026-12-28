"""What children inherit, which required names are missing, and which output leaf an execution
owns (#113; #108 revision 2 R2, R3).

Real children report the environment names they could see. Every value is synthetic.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from clo.adapters.base_adapter import OutputClaimError
from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.models.evaluation import ExecutionConfig, RunnerOutput
from clo.models.manifest import Manifest

DECLARED, UNDECLARED = "TEST_DECLARED_KEY", "TEST_UNDECLARED_TOKEN"
EMPTY, ZERO = "TEST_EMPTY", "TEST_ZERO"
VALUES = {DECLARED: "declared-value", UNDECLARED: "undeclared-value", EMPTY: "", ZERO: "0"}

_ARGS = (
    "import argparse, json, os, pathlib\n"
    "p = argparse.ArgumentParser()\n"
    "for a in ('--plugin-dir', '--manifest', '--policy', '--trace-dir', '--output-dir'):\n"
    "    p.add_argument(a)\n"
    "args, _ = p.parse_known_args()\n"
    f"seen = {{n: os.environ[n] for n in {tuple(VALUES)!r} if n in os.environ}}\n"
)
RUNNER = _ARGS + "print(json.dumps(seen))\n"
EVALUATOR = _ARGS + "import sys\nsys.stdin.read()\nprint(json.dumps({'aggregate_metrics': {}}))\n"
LEAF_WRITER = _ARGS + "pathlib.Path(args.output_dir, 'media.txt').write_text('first')\n"


def _config(tmp_path: Path, **extra: object) -> ExecutionConfig:
    return ExecutionConfig(
        policy_path=tmp_path / "clo" / "policy.yaml", trace_dir=tmp_path / "traces", **extra
    )


def _plugin(tmp_path: Path, runner: str, evaluator: str = EVALUATOR) -> Path:
    (tmp_path / "clo").mkdir()
    (tmp_path / "clo" / "runner.py").write_text(runner)
    (tmp_path / "clo" / "evaluator.py").write_text(evaluator)
    return tmp_path


@pytest.fixture
def ambient(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in VALUES.items():
        monkeypatch.setenv(name, value)


@pytest.mark.usefixtures("ambient")
class TestEveryChildInheritsTheEnvironment:
    def test_a_runner_inherits_every_variable_declared_or_not(self, tmp_path: Path) -> None:
        plugin = _plugin(tmp_path, RUNNER)
        manifest = Manifest.model_validate(
            {"id": "p", "name": "P", "secrets": {"required": [DECLARED]}}
        )

        output = CLISubprocessAdapter().run(plugin, manifest, _config(tmp_path))

        assert output.exit_code == 0, output.stderr
        assert json.loads(output.stdout or "") == VALUES

    def test_an_evaluator_inherits_every_variable_declared_or_not(self, tmp_path: Path) -> None:
        evaluator = _ARGS + "import sys\nsys.stdin.read()\n" + (
            "print(json.dumps({'aggregate_metrics': {}, 'judgment': 'unjudged',"
            " 'evidence_ref': json.dumps(seen)}))\n"
        )
        plugin = _plugin(tmp_path, RUNNER, evaluator)
        manifest = Manifest(id="p", name="P")

        result = CLISubprocessAdapter().evaluate(
            RunnerOutput(exit_code=0, stdout=""), plugin, manifest, _config(tmp_path)
        )

        assert json.loads(result.evidence_ref or "") == VALUES


@pytest.mark.usefixtures("ambient")
class TestAMissingRequiredNameIsNamedNotItsValue:
    def test_only_the_unset_names_are_missing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(DECLARED)
        manifest = Manifest.model_validate(
            {"id": "p", "name": "P", "secrets": {"required": [DECLARED, UNDECLARED]}}
        )

        assert manifest.secrets.missing() == [DECLARED]

    def test_an_empty_value_counts_as_missing_and_zero_counts_as_present(self) -> None:
        manifest = Manifest.model_validate(
            {"id": "p", "name": "P", "secrets": {"required": [EMPTY, ZERO]}}
        )

        assert manifest.secrets.missing() == [EMPTY]


class TestEveryExecutionHasItsOwnLeaf:
    def test_a_second_claim_of_a_leaf_is_refused_and_nothing_is_deleted(
        self, tmp_path: Path
    ) -> None:
        plugin = _plugin(tmp_path, LEAF_WRITER)
        experiment_dir = tmp_path / "output" / "run" / "exp-001"
        experiment_dir.mkdir(parents=True)
        unrelated = experiment_dir.parent / "standalone-media.txt"
        unrelated.write_text("keep")
        config = _config(tmp_path, experiment_dir=experiment_dir, output_dir=experiment_dir / "leaf")
        manifest = Manifest(id="p", name="P")
        adapter = CLISubprocessAdapter()

        assert adapter.run(plugin, manifest, config).exit_code == 0
        with pytest.raises(OutputClaimError):
            adapter.run(plugin, manifest, config)

        assert config.output_dir is not None
        assert (config.output_dir / "media.txt").read_text() == "first"
        assert unrelated.read_text() == "keep"
