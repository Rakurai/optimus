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
from tests.scripted_run import configure_optimizer, optimize_cli, scripted_run, stderr_error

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
DECLARATIONS = {"required": [RUNNER_KEY]}
TWO_REQUIRED = {"required": [RUNNER_KEY, DEMO_KEY]}
OLD_SHAPE = {
    "required": [RUNNER_KEY],
    "optional": [ENDPOINT],
    "scaffold": [ENDPOINT],
    "evaluator": {"required": [DEMO_KEY], "optional": [ANALYST]},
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
class TestEveryChildReceivesTheEnvironmentTheManifestRequires:
    def test_a_standalone_runner_and_evaluator_both_see_the_required_name_and_nothing_else(
        self, tmp_path: Path
    ) -> None:
        plugin, log = _plugin(tmp_path)
        steps(7)(plugin.repo)

        done = _evaluate(plugin)

        assert done.exit_code == 0, done.stderr
        assert _seen(log, "runner") == [{RUNNER_KEY: VALUES[RUNNER_KEY]}]
        assert _seen(log, "evaluator") == [{RUNNER_KEY: VALUES[RUNNER_KEY]}]

    def test_an_optimization_runner_and_evaluator_both_see_the_required_name_and_nothing_else(
        self, tmp_path: Path
    ) -> None:
        plugin, log = _plugin(tmp_path)

        with scripted_run(plugin, {"exp-001": [steps(7)]}, env=VALUES):
            done = optimize_cli(plugin, "--run-id", "run-scope", "--output", "json")

        assert done.exit_code == 0, done.stderr
        assert _seen(log, "runner") == [{RUNNER_KEY: VALUES[RUNNER_KEY]}]
        assert _seen(log, "evaluator") == [{RUNNER_KEY: VALUES[RUNNER_KEY]}]

    def test_the_keys_of_the_old_shape_are_not_read_and_their_names_are_not_forwarded(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        plugin, log = _plugin(tmp_path, OLD_SHAPE)
        monkeypatch.delenv(DEMO_KEY)
        steps(7)(plugin.repo)

        done = _evaluate(plugin)

        assert done.exit_code == 0, done.stderr
        assert _seen(log, "runner") == [{RUNNER_KEY: VALUES[RUNNER_KEY]}]
        assert _seen(log, "evaluator") == [{RUNNER_KEY: VALUES[RUNNER_KEY]}]


@pytest.mark.usefixtures("ambient")
class TestAMissingRequiredNameIsRefusedOnceAndNothingStarts:
    def test_optimize_names_the_missing_name_not_its_value_and_starts_nothing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        plugin, log = _plugin(tmp_path, TWO_REQUIRED)
        monkeypatch.delenv(RUNNER_KEY)

        with scripted_run(plugin, {}):
            done = optimize_cli(plugin, "--run-id", "run-scope", "--output", "json")

        error = stderr_error(done)
        assert done.exit_code == 1, done.stdout
        assert error["code"] == "missing_inputs"
        assert str(error["message"]).count(RUNNER_KEY) == 1
        assert DEMO_KEY not in str(error["message"])
        assert VALUES[DEMO_KEY] not in done.stdout + done.stderr
        assert _children(log, "runner") == []
        assert get_experiment_log(experiment_branch("run-scope"), cwd=plugin.repo) == []

    def test_evaluate_names_the_missing_name_not_its_value_and_starts_nothing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        plugin, log = _plugin(tmp_path, TWO_REQUIRED)
        monkeypatch.delenv(RUNNER_KEY)
        steps(7)(plugin.repo)

        done = _evaluate(plugin)

        error = stderr_error(done)
        assert done.exit_code == 1, done.stdout
        assert error["code"] == "SECRETS_MISSING"
        assert str(error["message"]).count(RUNNER_KEY) == 1
        assert VALUES[DEMO_KEY] not in done.stdout + done.stderr
        assert not log.exists()

    def test_an_empty_value_counts_as_missing_and_zero_counts_as_present(
        self, tmp_path: Path
    ) -> None:
        plugin, log = _plugin(tmp_path, {"required": [EMPTY, ZERO]})
        steps(7)(plugin.repo)

        done = _evaluate(plugin)

        assert done.exit_code == 1, done.stdout
        message = str(stderr_error(done)["message"])
        assert message.count(EMPTY) == 1
        assert ZERO not in message
        assert not log.exists()

    def test_scaffold_check_reports_the_missing_name_once(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        plugin, _ = _plugin(tmp_path)
        monkeypatch.delenv(RUNNER_KEY)

        done = cli.invoke(
            app, ["scaffold-check", "--plugin-dir", str(plugin.repo), "--output", "json"]
        )

        assert done.exit_code == 1
        assert done.stdout.count(RUNNER_KEY) == 1
        assert json.loads(done.stdout)["valid"] is False
        assert VALUES[RUNNER_KEY] not in done.stdout + done.stderr


@pytest.mark.usefixtures("ambient")
class TestAnInvalidNameIsRefusedAtLoadOnce:
    def test_evaluate_refuses_a_name_that_is_not_an_environment_name_and_starts_nothing(
        self, tmp_path: Path
    ) -> None:
        plugin, log = _plugin(tmp_path, {"required": ["NOT-A-NAME", RUNNER_KEY]})
        steps(7)(plugin.repo)

        done = _evaluate(plugin)

        error = stderr_error(done)
        assert done.exit_code == 1, done.stdout
        assert error["code"] == "MANIFEST_INVALID"
        assert str(error["message"]).count("is not a valid environment variable name") == 1
        assert RUNNER_KEY not in str(error["message"])
        assert not log.exists()


@pytest.mark.usefixtures("ambient")
class TestTheOptimizersCredentialNameMayBeDeclared:
    def test_a_bare_optimizer_section_naming_a_declared_variable_is_accepted(
        self, tmp_path: Path
    ) -> None:
        plugin, log = _plugin(tmp_path, {"required": [DEMO_KEY]})
        (plugin.repo / "clo" / "policy.yaml").write_text(f"optimizer:\n  api_key_env: {DEMO_KEY}\n")
        steps(7)(plugin.repo)

        done = _evaluate(plugin)

        assert done.exit_code == 0, done.stderr
        assert _seen(log, "runner") == [{DEMO_KEY: VALUES[DEMO_KEY]}]

    def test_an_optimization_whose_credential_name_is_declared_runs_and_prints_no_value(
        self, tmp_path: Path
    ) -> None:
        plugin, log = _plugin(tmp_path, {"required": ["MY_OPTIMIZER_KEY"]})
        configure_optimizer(plugin, "api_key_env: MY_OPTIMIZER_KEY")

        with scripted_run(plugin, {"exp-001": [steps(7)]}, env={"MY_OPTIMIZER_KEY": "secret-x"}):
            done = optimize_cli(plugin, "--run-id", "run-scope", "--output", "json")

        assert done.exit_code == 0, done.stderr
        assert "secret-x" not in done.stdout + done.stderr
        assert len(_children(log, "runner")) == 1

    def test_the_sdks_own_key_may_be_declared_too(self, tmp_path: Path) -> None:
        plugin, _ = _plugin(tmp_path, {"required": ["ANTHROPIC_API_KEY"]})

        with scripted_run(plugin, {"exp-001": [steps(7)]}):
            done = optimize_cli(plugin, "--run-id", "run-scope", "--output", "json")

        assert done.exit_code == 0, done.stderr


@pytest.mark.usefixtures("ambient")
class TestEveryExecutionHasItsOwnIdentityAndLeaf:
    def test_each_attempt_gets_its_own_id_and_a_fresh_leaf(self, tmp_path: Path) -> None:
        plugin, log = _plugin(tmp_path)

        with scripted_run(plugin, {"exp-001": [steps(0), steps(7)]}):
            done = optimize_cli(plugin, "--run-id", "run-scope", "--output", "json")

        assert done.exit_code == 0, done.stderr
        run_id = json.loads(done.stdout)["run_id"]
        output = plugin.repo / "clo" / "output" / run_id
        contexts = ContextRecordingAdapter.runs
        assert [c.experiment_id for _, c in contexts] == ["exp-001", "exp-001"]
        assert len({(c.experiment_id, c.attempt_id) for _, c in contexts}) == 2  # noqa: PLR2004
        for checkout, config in contexts:
            assert (config.run_id, config.project_dir) == (run_id, plugin.repo)
            assert checkout != plugin.repo
            assert config.experiment_dir == output / str(config.experiment_id)
            assert config.output_dir is not None
            assert config.output_dir.parent == config.experiment_dir
        leaves = [c.output_dir for _, c in contexts]
        assert [Path(str(child["output_dir"])) for child in _children(log, "runner")] == leaves
        (record,) = get_experiment_log(experiment_branch("run-scope"), cwd=plugin.repo)
        assert leaves[-1] is not None
        assert record.output_subpath == str(leaves[-1].relative_to(output.parent))
        assert (leaves[0] / "media.txt").read_text() == "steps=0"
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
class TestOutputThatIsNotThisRunsIsNeverRemoved:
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
