"""Who receives which input, and which output leaf an execution owns (#113; #108 revision 2 R2, R3).

Real children report the declared names they could see and the output directory they were given.
The platform fixture of ``tests/fixtures/scoped_adapter.py`` reports the context it was handed.
Every value is synthetic.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import Result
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
RUNNER_KEY, ENDPOINT, ANALYST, STANDALONE_RUN, AMBIENT = (
    "TEST_RUNNER_KEY",
    "TEST_ENDPOINT_URL",
    "TEST_ANALYST_KEY",
    "TEST_STANDALONE_RUN",
    "TEST_AMBIENT_TOKEN",
)
DEMO_KEY, EMPTY, ZERO = "DEMO_KEY", "TEST_EMPTY", "TEST_ZERO"
VALUES = {
    RUNNER_KEY: "runner-value",
    ENDPOINT: "http://endpoint.invalid",
    ANALYST: "analyst-value",
    STANDALONE_RUN: "standalone-run-value",
    AMBIENT: "ambient-value",
    DEMO_KEY: "demo-value",
    EMPTY: "",
    ZERO: "0",
}
DECLARATIONS = {
    "required": [RUNNER_KEY],
    "optional": [ENDPOINT],
    "scaffold": [ENDPOINT],
    "evaluator": {"optional": [ANALYST]},
    "standalone_run_id": STANDALONE_RUN,
}

CHILD = '''\
import argparse, json, os, sys
from pathlib import Path

p = argparse.ArgumentParser()
for a in ("--plugin-dir", "--manifest", "--policy", "--trace-dir", "--output-dir"):
    p.add_argument(a, default=None)
args = p.parse_args()
seen = {n: os.environ[n] for n in __NAMES__ if n in os.environ}
with open(__LOG__, "a") as fh:
    fh.write(json.dumps({"role": __ROLE__, "seen": seen, "output_dir": args.output_dir}) + "\\n")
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
        CHILD.replace("__NAMES__", repr(tuple(VALUES)))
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
    manifest["secrets"] = DECLARATIONS if secrets is None else secrets
    manifest_path.write_text(json.dumps(manifest, indent=2))
    add_and_commit("scoped children", cwd=plugin.repo)
    ContextRecordingAdapter.reset()
    return plugin, log


def _children(log: Path, role: str) -> list[dict[str, object]]:
    if not log.exists():
        return []
    lines = [json.loads(line) for line in log.read_text().splitlines()]
    return [line for line in lines if line["role"] == role]


def _seen(log: Path, role: str) -> list[object]:
    return [child["seen"] for child in _children(log, role)]


def _evaluate(plugin: Plugin) -> Result:
    return cli.invoke(app, ["evaluate", "--plugin-dir", str(plugin.repo), "--output", "json"])


@pytest.fixture
def ambient(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in VALUES.items():
        monkeypatch.setenv(name, value)


@pytest.mark.usefixtures("ambient")
class TestEachRecipientReceivesOnlyItsOwnDeclaredInputs:
    def test_a_standalone_runner_gets_its_inputs_and_the_run_id_and_the_evaluator_only_the_key(
        self, tmp_path: Path
    ) -> None:
        plugin, log = _plugin(tmp_path)
        steps(7)(plugin.repo)

        done = _evaluate(plugin)

        assert done.exit_code == 0, done.stderr
        assert _seen(log, "runner") == [
            {k: VALUES[k] for k in (RUNNER_KEY, ENDPOINT, STANDALONE_RUN)}
        ]
        assert _seen(log, "evaluator") == [{ANALYST: VALUES[ANALYST]}]

    def test_the_standalone_context_has_no_optimization_identity_or_assigned_leaf(
        self, tmp_path: Path
    ) -> None:
        plugin, log = _plugin(tmp_path)
        steps(7)(plugin.repo)

        _evaluate(plugin)

        ((_, config),) = ContextRecordingAdapter.runs
        assert config.project_dir == plugin.repo
        for absent in ("run_id", "experiment_id", "attempt_id", "experiment_dir", "output_dir"):
            assert getattr(config, absent) is None, absent
        assert [c["output_dir"] for c in _children(log, "runner")] == [None]

    def test_a_required_evaluator_input_that_is_unset_stops_before_any_child(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        plugin, log = _plugin(tmp_path, {"evaluator": {"required": [ANALYST]}})
        steps(7)(plugin.repo)
        monkeypatch.delenv(ANALYST)

        done = _evaluate(plugin)

        assert done.exit_code == 1
        assert stderr_error(done)["code"] == "SECRETS_MISSING"
        assert ANALYST in str(stderr_error(done)["message"])
        assert _children(log, "runner") == []

    def test_optimize_with_a_required_input_unset_is_aborted_for_missing_inputs_and_starts_nothing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        plugin, log = _plugin(tmp_path)
        monkeypatch.delenv(RUNNER_KEY)

        with scripted_run(plugin, {}):
            done = optimize_cli(plugin, "--run-id", "run-scope", "--output", "json")

        shown = json.loads(done.stdout)
        assert done.exit_code == 0, done.stderr
        assert (shown["status"], shown["completion_reason"]) == ("aborted", "missing_inputs")
        assert RUNNER_KEY in shown["stop_reason"]
        assert VALUES[ANALYST] not in done.stdout
        assert _children(log, "runner") == []
        assert run_branches(plugin) == []

    def test_a_required_value_of_zero_is_a_value_and_an_unset_optional_one_stays_absent(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        plugin, log = _plugin(tmp_path, {"required": [ZERO], "optional": [RUNNER_KEY]})
        steps(7)(plugin.repo)
        monkeypatch.delenv(RUNNER_KEY)

        done = _evaluate(plugin)

        assert done.exit_code == 0, done.stderr
        assert _seen(log, "runner") == [{ZERO: "0"}]

    def test_a_required_value_that_is_empty_stops_before_any_child(self, tmp_path: Path) -> None:
        plugin, log = _plugin(tmp_path, {"required": [EMPTY]})
        steps(7)(plugin.repo)

        done = _evaluate(plugin)

        assert done.exit_code == 1
        assert stderr_error(done)["code"] == "SECRETS_MISSING"
        assert not log.exists()

    def test_the_policys_credential_name_cannot_be_declared_even_in_a_bare_optimizer_section(
        self, tmp_path: Path
    ) -> None:
        plugin, log = _plugin(tmp_path, {"required": [DEMO_KEY]})
        (plugin.repo / "clo" / "policy.yaml").write_text(f"optimizer:\n  api_key_env: {DEMO_KEY}\n")
        steps(7)(plugin.repo)

        done = _evaluate(plugin)

        assert done.exit_code == 1
        assert stderr_error(done)["code"] == "DECLARATION_CONFLICT"
        assert VALUES[DEMO_KEY] not in done.stdout + done.stderr
        assert not log.exists()

    def test_the_scaffold_probe_never_receives_the_policys_credential(self, tmp_path: Path) -> None:
        plugin, _ = _plugin(tmp_path, {"scaffold": [DEMO_KEY]})
        configure_optimizer(plugin, f"api_key_env: {DEMO_KEY}")

        done = cli.invoke(
            app, ["scaffold-check", "--plugin-dir", str(plugin.repo), "--output", "json"]
        )

        assert json.loads(done.stdout)["valid"] is False
        assert ContextRecordingAdapter.scaffolds == []
        assert VALUES[DEMO_KEY] not in done.stdout + done.stderr

    def test_an_optimization_runner_gets_its_inputs_only_and_the_evaluator_only_the_key(
        self, tmp_path: Path
    ) -> None:
        plugin, log = _plugin(tmp_path)

        with scripted_run(plugin, {"exp-001": [steps(7)]}, env=VALUES):
            done = optimize_cli(plugin, "--run-id", "run-scope", "--output", "json")

        assert done.exit_code == 0, done.stderr
        assert _seen(log, "runner") == [{k: VALUES[k] for k in (RUNNER_KEY, ENDPOINT)}] * 2
        assert _seen(log, "evaluator") == [{ANALYST: VALUES[ANALYST]}] * 2

    def test_the_scaffold_probe_gets_the_shared_endpoint_and_no_runner_credential(
        self, tmp_path: Path
    ) -> None:
        plugin, _ = _plugin(tmp_path)

        done = cli.invoke(
            app, ["scaffold-check", "--plugin-dir", str(plugin.repo), "--output", "json"]
        )

        assert json.loads(done.stdout) == {"valid": True, "errors": []}
        assert ContextRecordingAdapter.scaffolds == [{ENDPOINT: VALUES[ENDPOINT]}]


@pytest.mark.usefixtures("ambient")
class TestEveryExecutionHasItsOwnIdentityAndLeaf:
    def test_the_baseline_and_each_attempt_get_stable_ids_and_fresh_leaves(
        self, tmp_path: Path
    ) -> None:
        plugin, log = _plugin(tmp_path)

        with scripted_run(plugin, {"exp-001": [steps(0), steps(7)]}):
            done = optimize_cli(plugin, "--run-id", "run-scope", "--output", "json")

        assert done.exit_code == 0, done.stderr
        output = plugin.repo / "clo" / "output" / "run-scope"
        contexts = ContextRecordingAdapter.runs
        assert [c.experiment_id for _, c in contexts] == ["baseline", "exp-001", "exp-001"]
        assert len({(c.experiment_id, c.attempt_id) for _, c in contexts}) == 3
        for checkout, config in contexts:
            assert (config.run_id, config.project_dir) == ("run-scope", plugin.repo)
            assert checkout != plugin.repo
            assert config.experiment_dir == output / str(config.experiment_id)
            assert config.output_dir is not None
            assert config.output_dir.parent == config.experiment_dir
        leaves = [c.output_dir for _, c in contexts]
        assert [Path(str(child["output_dir"])) for child in _children(log, "runner")] == leaves
        (record,) = get_experiment_log(experiment_branch("run-scope"), cwd=plugin.repo)
        assert leaves[-1] is not None
        assert record.output_subpath == str(leaves[-1].relative_to(output.parent))
        assert (leaves[1] / "media.txt").read_text() == "steps=0"
        assert (leaves[-1] / "media.txt").read_text() == "steps=7"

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
            output_dir=experiment_dir / "leaf",
        )
        manifest = Manifest(id="p", name="P")
        adapter = CLISubprocessAdapter()

        assert adapter.run(tmp_path, manifest, config).exit_code == 0
        with pytest.raises(OutputClaimError):
            adapter.run(tmp_path, manifest, config)

        assert config.output_dir is not None
        assert (config.output_dir / "media.txt").read_text() == "first"
        assert unrelated.read_text() == "keep"


@pytest.mark.usefixtures("ambient")
class TestOutputThatIsNotThisExecutionsIsNeverRemoved:
    @pytest.mark.parametrize("experiment", ["baseline", "exp-001"])
    def test_a_foreign_claim_stops_the_execution_and_keeps_every_file(
        self, tmp_path: Path, experiment: str
    ) -> None:
        plugin, log = _plugin(tmp_path)
        with scripted_run(plugin, {"exp-001": [steps(7)]}):
            optimize_cli(plugin, "--run-id", "run-probe", "--output", "json")
        leaf = next(
            c.output_dir.name
            for _, c in ContextRecordingAdapter.runs
            if c.experiment_id == experiment and c.output_dir
        )
        before = len(_children(log, "runner"))
        claimed = plugin.repo / "clo" / "output" / "run-z" / experiment / leaf
        claimed.mkdir(parents=True)
        (claimed / "keep.bin").write_bytes(b"keep")
        (claimed.parent / "sibling.bin").write_bytes(b"sibling")

        with scripted_run(plugin, {"exp-001": [steps(7)]}):
            done = optimize_cli(plugin, "--run-id", "run-z", "--output", "json")

        assert done.exit_code == 1, done.stdout
        assert stderr_error(done)["code"] == "OUTPUT_CLAIMED"
        assert (claimed / "keep.bin").read_bytes() == b"keep"
        assert (claimed.parent / "sibling.bin").read_bytes() == b"sibling"
        assert len(_children(log, "runner")) == before + (0 if experiment == "baseline" else 1)

    def test_a_look_alike_directory_git_does_not_know_does_not_authorize_deleting_output(
        self, tmp_path: Path
    ) -> None:
        plugin, _ = _plugin(tmp_path)
        kept = plugin.repo / "clo" / "output" / "run-z" / "exp-001" / "keep.bin"
        kept.parent.mkdir(parents=True)
        kept.write_bytes(b"keep")
        (plugin.repo / ".clo-worktrees" / "wt-run-z-exp-001").mkdir(parents=True)

        with scripted_run(plugin, {"exp-001": [steps(7)]}):
            done = optimize_cli(plugin, "--run-id", "run-z", "--output", "json")

        assert done.exit_code == 0, done.stderr
        assert kept.read_bytes() == b"keep"

    def test_an_agent_stop_leaves_unrecorded_and_other_runs_output_alone(
        self, tmp_path: Path
    ) -> None:
        plugin, _ = _plugin(tmp_path)
        output = plugin.repo / "clo" / "output"
        kept = [output / run / "exp-001" / "keep.bin" for run in ("run-z", "other")]
        for path in kept:
            path.parent.mkdir(parents=True)
            path.write_bytes(b"keep")

        with scripted_run(plugin, {"exp-001": [steps(7)]}, stop_on=frozenset({"exp-001"})):
            done = optimize_cli(plugin, "--run-id", "run-z", "--output", "json")

        assert done.exit_code == 0, done.stderr
        assert [path.read_bytes() for path in kept] == [b"keep", b"keep"]


class TestConflictingDeclarationsAreRefusedBeforeAnythingLaunches:
    CONFLICTS = {
        "required and optional": {"required": [ENDPOINT], "optional": [ENDPOINT]},
        "runner and evaluator": {"optional": [ENDPOINT], "evaluator": {"required": [ENDPOINT]}},
        "run id and runner": {"optional": [ENDPOINT], "standalone_run_id": ENDPOINT},
        "not a name": {"optional": ["NOT A NAME"]},
        "the SDK key": {"optional": ["ANTHROPIC_API_KEY"]},
        "the SDK oauth token": {"evaluator": {"optional": ["CLAUDE_CODE_OAUTH_TOKEN"]}},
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

    def test_a_custom_named_optimizer_credential_cannot_be_declared_and_no_value_is_printed(
        self, tmp_path: Path
    ) -> None:
        plugin, log = _plugin(tmp_path, {"required": ["MY_OPTIMIZER_KEY"]})
        configure_optimizer(plugin, "api_key_env: MY_OPTIMIZER_KEY")

        with scripted_run(plugin, {"exp-001": [steps(7)]}, env={"MY_OPTIMIZER_KEY": "secret-x"}):
            done = optimize_cli(plugin, "--run-id", "run-scope", "--output", "json")

        assert done.exit_code == 1, done.stdout
        assert stderr_error(done)["code"] == "DECLARATION_CONFLICT"
        assert "MY_OPTIMIZER_KEY" in done.stderr
        assert "secret-x" not in done.stdout + done.stderr
        assert not log.exists()

    def test_standalone_evaluation_refuses_without_launching_a_child(self, tmp_path: Path) -> None:
        plugin, log = _plugin(tmp_path, self.CONFLICTS["required and optional"])

        done = _evaluate(plugin)

        assert done.exit_code == 1
        assert stderr_error(done)["code"] == "DECLARATION_CONFLICT"
        assert not log.exists()

    def test_the_scaffold_check_reports_the_conflict_without_probing(self, tmp_path: Path) -> None:
        plugin, _ = _plugin(tmp_path, self.CONFLICTS["runner and evaluator"])

        done = cli.invoke(
            app, ["scaffold-check", "--plugin-dir", str(plugin.repo), "--output", "json"]
        )

        result = json.loads(done.stdout)
        assert result["valid"] is False
        assert any(ENDPOINT in e for e in result["errors"])
        assert ContextRecordingAdapter.scaffolds == []
