"""Who receives which input, and which output leaf an execution owns (#113; #108 revision 2 R2, R3).

Real children report the declared names they could see. The platform fixture of
``tests/fixtures/scoped_adapter.py`` reports the context it was handed. Every value is synthetic.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from clo.adapters.base_adapter import OutputClaimError
from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.cli.app import app
from clo.core.git_ops import get_experiment_log
from clo.models.evaluation import ExecutionConfig
from clo.models.manifest import Manifest
from tests.fixtures.scoped_adapter import ContextRecordingAdapter
from tests.git_helpers import add_and_commit
from tests.git_record_support import Plugin, experiment_branch, seed_plugin, steps
from tests.run_start_support import run_branches, stderr_error
from tests.scripted_run import configure_optimizer, optimize_cli, scripted_run

cli = CliRunner(mix_stderr=False)
ADAPTER = "tests.fixtures.scoped_adapter:ContextRecordingAdapter"
ENDPOINT, ANALYST, STANDALONE_RUN, AMBIENT = (
    "TEST_ENDPOINT_URL",
    "TEST_ANALYST_KEY",
    "TEST_STANDALONE_RUN",
    "TEST_AMBIENT_TOKEN",
)
VALUES = {
    ENDPOINT: "http://endpoint.invalid",
    ANALYST: "analyst-value",
    STANDALONE_RUN: "standalone-run-value",
    AMBIENT: "ambient-value",
}
NAMES = tuple(VALUES)

CHILD = '''\
import argparse, json, os, sys
from pathlib import Path

p = argparse.ArgumentParser()
for a in ("--plugin-dir", "--manifest", "--policy", "--trace-dir", "--output-dir"):
    p.add_argument(a, default=None)
args = p.parse_args()
seen = {n: os.environ[n] for n in __NAMES__ if n in os.environ}
with open(__LOG__, "a") as fh:
    fh.write(json.dumps({"role": __ROLE__, "seen": seen}) + "\\n")
__BODY__
'''
RUNNER_BODY = '''\
steps = int(next(l for l in (Path(args.plugin_dir) / "surfaces" / "sampler.yaml").read_text()
                 .splitlines() if l.startswith("steps:")).split(":")[1])
if args.output_dir:
    (Path(args.output_dir) / "media.txt").write_text("steps=%s" % steps)
if steps <= 0:
    sys.exit(1)
print("ok")'''
EVALUATOR_BODY = 'sys.stdin.read()\nprint(json.dumps({"aggregate_metrics": {"score": 0.5}}))'


def _child(role: str, body: str, log: Path) -> str:
    return (
        CHILD.replace("__NAMES__", repr(NAMES))
        .replace("__LOG__", repr(str(log)))
        .replace("__ROLE__", repr(role))
        .replace("__BODY__", body)
    )


def _plugin(
    tmp_path: Path, secrets: dict[str, object] | None = None, *, max_iterations: int = 1
) -> tuple[Plugin, Path]:
    plugin = seed_plugin(tmp_path / "p", max_iterations=max_iterations)
    log = tmp_path / "children.jsonl"
    clo = plugin.repo / "clo"
    (clo / "runner.py").write_text(_child("runner", RUNNER_BODY, log))
    (clo / "evaluator.py").write_text(_child("evaluator", EVALUATOR_BODY, log))
    manifest_path = clo / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["platform"] = ADAPTER
    manifest["secrets"] = secrets or {
        "required": [],
        "optional": [ENDPOINT],
        "evaluator": [ANALYST],
        "standalone_run_id": STANDALONE_RUN,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2))
    add_and_commit("scoped children", cwd=plugin.repo)
    ContextRecordingAdapter.reset()
    return plugin, log


def _seen(log: Path, role: str) -> list[dict[str, str]]:
    lines = [json.loads(line) for line in log.read_text().splitlines()]
    return [line["seen"] for line in lines if line["role"] == role]


@pytest.fixture
def ambient(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in VALUES.items():
        monkeypatch.setenv(name, value)


@pytest.mark.usefixtures("ambient")
class TestEachRecipientReceivesOnlyItsOwnDeclaredInputs:
    def test_a_standalone_runner_gets_the_endpoint_and_the_run_id_and_the_evaluator_only_the_key(
        self, tmp_path: Path
    ) -> None:
        plugin, log = _plugin(tmp_path)
        steps(7)(plugin.repo)

        done = cli.invoke(app, ["evaluate", "--plugin-dir", str(plugin.repo), "--output", "json"])

        assert done.exit_code == 0, done.stderr
        assert _seen(log, "runner") == [
            {ENDPOINT: VALUES[ENDPOINT], STANDALONE_RUN: VALUES[STANDALONE_RUN]}
        ]
        assert _seen(log, "evaluator") == [{ANALYST: VALUES[ANALYST]}]

    def test_the_standalone_context_has_no_optimization_identity_or_assigned_leaf(
        self, tmp_path: Path
    ) -> None:
        plugin, _ = _plugin(tmp_path)
        steps(7)(plugin.repo)

        cli.invoke(app, ["evaluate", "--plugin-dir", str(plugin.repo), "--output", "json"])

        ((_, config),) = ContextRecordingAdapter.runs
        assert config.project_dir == plugin.repo
        for absent in ("run_id", "experiment_id", "attempt_id", "experiment_dir", "output_dir"):
            assert getattr(config, absent) is None, absent
        assert (plugin.repo / "clo" / "output" / "standalone" / "media.txt").exists() is False

    def test_an_optimization_runner_gets_the_endpoint_only_and_the_evaluator_only_the_key(
        self, tmp_path: Path
    ) -> None:
        plugin, log = _plugin(tmp_path)

        with scripted_run(plugin, {"exp-001": [steps(7)]}, env=VALUES):
            done = optimize_cli(plugin, "--run-id", "run-scope", "--output", "json")

        assert done.exit_code == 0, done.stderr
        runners, evaluators = _seen(log, "runner"), _seen(log, "evaluator")
        assert runners == [{ENDPOINT: VALUES[ENDPOINT]}] * 2
        assert evaluators == [{ANALYST: VALUES[ANALYST]}] * 2

    def test_the_scaffold_probe_gets_the_shared_declared_endpoint_and_nothing_else(
        self, tmp_path: Path
    ) -> None:
        plugin, _ = _plugin(tmp_path)

        done = cli.invoke(
            app, ["scaffold-check", "--plugin-dir", str(plugin.repo), "--output", "json"]
        )

        assert json.loads(done.stdout) == {"valid": True, "errors": []}
        assert ContextRecordingAdapter.scaffolds == [{ENDPOINT: VALUES[ENDPOINT]}]


class TestEveryExecutionHasItsOwnIdentityAndLeaf:
    def test_the_baseline_and_each_attempt_of_an_experiment_get_stable_ids_and_fresh_leaves(
        self, tmp_path: Path
    ) -> None:
        plugin, log = _plugin(tmp_path)

        with scripted_run(plugin, {"exp-001": [steps(0), steps(7)]}):
            done = optimize_cli(plugin, "--run-id", "run-scope", "--output", "json")

        assert done.exit_code == 0, done.stderr
        output = plugin.repo / "clo" / "output" / "run-scope"
        contexts = ContextRecordingAdapter.runs
        assert [(c.experiment_id, c.attempt_id) for _, c in contexts] == [
            ("baseline", "attempt-001"),
            ("exp-001", "attempt-001"),
            ("exp-001", "attempt-002"),
        ]
        for checkout, config in contexts:
            assert config.run_id == "run-scope"
            assert config.project_dir == plugin.repo
            assert checkout != plugin.repo
            assert config.experiment_dir == output / str(config.experiment_id)
            assert config.experiment_dir is not None
            assert config.output_dir == config.experiment_dir / str(config.attempt_id)
            assert config.policy_path.name == "policy.yaml"
        assert len(_seen(log, "runner")) == 3
        assert [(c.experiment_id, c.attempt_id) for c in ContextRecordingAdapter.evaluations] == [
            ("baseline", "attempt-001"),
            ("exp-001", "attempt-002"),
        ]
        (record,) = get_experiment_log(experiment_branch("run-scope"), cwd=plugin.repo)
        assert record.output_subpath == "run-scope/exp-001/attempt-002"
        assert (output / record.experiment_id / "attempt-001" / "media.txt").read_text() == (
            "steps=0"
        )
        assert (output / record.experiment_id / "attempt-002" / "media.txt").read_text() == (
            "steps=7"
        )

    def test_a_second_claim_of_a_leaf_is_refused_and_nothing_is_deleted(
        self, tmp_path: Path
    ) -> None:
        (tmp_path / "clo").mkdir()
        (tmp_path / "clo" / "runner.py").write_text(
            "import argparse, pathlib\n"
            "p = argparse.ArgumentParser()\n"
            "for a in ('--plugin-dir', '--manifest', '--policy', '--trace-dir', '--output-dir'):\n"
            "    p.add_argument(a)\n"
            "pathlib.Path(p.parse_args().output_dir, 'media.txt').write_text('first')\n"
        )
        experiment_dir = tmp_path / "output" / "run" / "exp-001"
        experiment_dir.mkdir(parents=True)
        unrelated = experiment_dir.parent / "standalone-media.txt"
        unrelated.write_text("keep")
        config = ExecutionConfig(
            policy_path=tmp_path / "clo" / "policy.yaml",
            trace_dir=tmp_path / "traces",
            experiment_dir=experiment_dir,
            output_dir=experiment_dir / "attempt-001",
        )
        manifest = Manifest(id="p", name="P")
        adapter = CLISubprocessAdapter()

        assert adapter.run(tmp_path, manifest, config).exit_code == 0
        with pytest.raises(OutputClaimError):
            adapter.run(tmp_path, manifest, config)

        assert config.output_dir is not None
        assert (config.output_dir / "media.txt").read_text() == "first"
        assert unrelated.read_text() == "keep"


class TestConflictingDeclarationsAreRefusedBeforeAnythingLaunches:
    CONFLICTS = {
        "required and optional": {"required": [ENDPOINT], "optional": [ENDPOINT]},
        "shared and evaluator": {"optional": [ENDPOINT], "evaluator": [ENDPOINT]},
        "run id and shared": {"optional": [ENDPOINT], "standalone_run_id": ENDPOINT},
        "not a name": {"optional": ["NOT A NAME"]},
        "the optimizer credential": {"optional": ["ANTHROPIC_API_KEY"]},
    }

    @pytest.mark.parametrize("name", list(CONFLICTS))
    def test_optimize_refuses_with_a_corrective_error_and_no_run(
        self, tmp_path: Path, name: str
    ) -> None:
        plugin, log = _plugin(tmp_path, self.CONFLICTS[name])

        with scripted_run(plugin, {"exp-001": [steps(7)]}) as run:
            done = optimize_cli(plugin, "--run-id", "run-scope", "--output", "json")

        assert done.exit_code == 1, done.stdout
        assert stderr_error(done)["code"] == "DECLARATION_CONFLICT"
        assert run.conversations == 0
        assert run_branches(plugin) == []
        assert not log.exists()

    def test_a_custom_named_optimizer_credential_cannot_be_declared_either(
        self, tmp_path: Path
    ) -> None:
        plugin, log = _plugin(tmp_path, {"required": ["MY_OPTIMIZER_KEY"]})
        configure_optimizer(plugin, "api_key_env: MY_OPTIMIZER_KEY")

        with scripted_run(plugin, {"exp-001": [steps(7)]}, env={"MY_OPTIMIZER_KEY": "x"}):
            done = optimize_cli(plugin, "--run-id", "run-scope", "--output", "json")

        assert done.exit_code == 1, done.stdout
        assert stderr_error(done)["code"] == "DECLARATION_CONFLICT"
        assert not log.exists()

    def test_standalone_evaluation_refuses_without_launching_a_child(self, tmp_path: Path) -> None:
        plugin, log = _plugin(tmp_path, self.CONFLICTS["required and optional"])

        done = cli.invoke(app, ["evaluate", "--plugin-dir", str(plugin.repo), "--output", "json"])

        assert done.exit_code == 1
        assert stderr_error(done)["code"] == "DECLARATION_CONFLICT"
        assert not log.exists()

    def test_the_scaffold_check_reports_the_conflict_without_probing(self, tmp_path: Path) -> None:
        plugin, _ = _plugin(tmp_path, self.CONFLICTS["shared and evaluator"])

        done = cli.invoke(
            app, ["scaffold-check", "--plugin-dir", str(plugin.repo), "--output", "json"]
        )

        result = json.loads(done.stdout)
        assert result["valid"] is False
        assert any("one owner" in e for e in result["errors"])
        assert ContextRecordingAdapter.scaffolds == []
