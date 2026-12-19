"""The authoring route through the commands an author runs (#135; R1, R2).

Each case drives ``clo`` as an author does: the generated project, the invoice example, an
absolute and a relative plugin directory, and a layout or setting that is wrong. Nothing here opens
a conversation except the relative-path run, which uses the scripted offline conversation.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from click.testing import Result
from typer.testing import CliRunner

from clo.cli.app import app
from clo.core.git_ops import get_experiment_log
from tests.git_record_support import ensure_branch, experiment_branch, seed_plugin, steps
from tests.scripted_run import scripted_run, stderr_error

cli = CliRunner(mix_stderr=False)
EXAMPLE = Path(__file__).parent.parent / "examples" / "invoice-extractor"
NOTHING_PRINTED = "import json\nprint(json.dumps({}))\n"
CRASHES = "raise SystemExit(3)\n"


def _scaffold(parent: Path, monkeypatch: pytest.MonkeyPatch, name: str = "demo") -> Path:
    monkeypatch.chdir(parent)
    done = cli.invoke(app, ["scaffold", name])
    assert done.exit_code == 0, done.stderr
    return parent / name


def _evaluate(plugin_dir: str | Path) -> Result:
    return cli.invoke(app, ["evaluate", "--plugin-dir", str(plugin_dir), "--output", "json"])


def _metrics(done: Result) -> dict[str, float]:
    assert done.exit_code == 0, done.stderr
    metrics: dict[str, float] = json.loads(done.stdout)["aggregate_metrics"]
    return metrics


@pytest.fixture
def example(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A copy of the invoice example, run from a shell that holds none of its declared secrets."""
    monkeypatch.delenv("AZURE_OPENAI_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    return Path(shutil.copytree(EXAMPLE, tmp_path / "invoice-extractor"))


class TestARelativePluginDirectoryIsTheSamePlugin:
    """The child scripts run in the plugin directory, so a path that is only right from the
    author's own directory must still name the same plugin."""

    def test_evaluate_gives_the_score_it_gives_for_the_absolute_path(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        plugin = _scaffold(tmp_path, monkeypatch)
        absolute = _metrics(_evaluate(plugin))

        assert _metrics(_evaluate(plugin.name)) == absolute

    def test_optimize_records_the_experiment(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        monkeypatch.chdir(plugin.repo.parent)
        branch = ensure_branch(plugin, experiment_branch("run-rel"))

        with scripted_run(plugin, {"exp-001": [steps(7)]}):
            done = cli.invoke(
                app,
                ["optimize", "--plugin-dir", plugin.repo.name, "--branch", branch,
                 "--output", "json"],
            )

        assert done.exit_code == 0, done.stderr
        records = get_experiment_log(experiment_branch("run-rel"), cwd=plugin.repo)
        assert [(r.experiment_id, r.outcome) for r in records] == [("exp-001", "measured")]


class TestScaffoldNeverOverwritesAnAuthorsFiles:
    def test_scaffolding_onto_an_existing_plugin_refuses_and_changes_nothing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        plugin = _scaffold(tmp_path, monkeypatch)
        mine = {
            "plugin/prompts/main.md": "MY PROMPT\n",
            "plugin/run.py": "print('MY PLUGIN')\n",
            "clo/policy.yaml": "objective:\n  primary_metric: mine\n",
        }
        for rel, text in mine.items():
            (plugin / rel).write_text(text)

        done = cli.invoke(app, ["scaffold", plugin.name])

        assert done.exit_code != 0
        assert {rel: (plugin / rel).read_text() for rel in mine} == mine


    def test_a_dangling_link_at_a_destination_is_a_conflict_and_nothing_is_written(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmp_path / "demo" / "clo").mkdir(parents=True)
        (tmp_path / "demo" / "clo" / "policy.yaml").symlink_to(tmp_path / "missing.yaml")
        monkeypatch.chdir(tmp_path)

        done = cli.invoke(app, ["scaffold", "demo", "--output", "json"])

        assert done.exit_code == 1
        assert "clo/policy.yaml" in str(stderr_error(done)["message"])
        assert not (tmp_path / "missing.yaml").exists()
        assert not (tmp_path / "demo" / "plugin").exists()


class TestTheGeneratedPluginIsMeasuredForReal:
    """A generated plugin must give a score that follows its output, a real zero included, and a
    plugin that fails must not pass as a score."""

    def test_the_score_follows_what_the_plugin_prints_down_to_zero(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        plugin = _scaffold(tmp_path, monkeypatch)
        stock = _metrics(_evaluate(plugin))["accuracy"]

        (plugin / "plugin" / "run.py").write_text(NOTHING_PRINTED)
        nothing = _metrics(_evaluate(plugin))["accuracy"]

        assert nothing == 0.0
        assert stock > nothing

    def test_a_plugin_that_crashes_is_a_failed_run_not_a_score(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        plugin = _scaffold(tmp_path, monkeypatch)
        (plugin / "plugin" / "run.py").write_text(CRASHES)

        done = _evaluate(plugin)

        assert done.exit_code != 0
        assert "aggregate_metrics" not in done.stdout
        assert str(stderr_error(done)["message"]).strip()


class TestAnInvalidLayoutIsNonzeroInEveryFormat:
    def test_scaffold_check_with_a_missing_runner_exits_nonzero_in_json(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        plugin = _scaffold(tmp_path, monkeypatch)
        (plugin / "clo" / "runner.py").unlink()

        done = cli.invoke(
            app, ["scaffold-check", "--plugin-dir", str(plugin), "--output", "json"]
        )

        error = stderr_error(done)
        assert done.exit_code == 1
        assert json.loads(done.stdout)["valid"] is False
        assert "runner.py" in str(error["message"])


class TestTheInvoiceExampleRunsAsShipped:
    @pytest.mark.parametrize("how", ["absolute", "relative"])
    def test_it_scores_without_the_credential_it_never_uses(
        self, example: Path, how: str
    ) -> None:
        done = _evaluate(example if how == "absolute" else example.name)

        assert _metrics(done)["field_f1"] == 1.0

    def test_a_runner_that_prints_no_result_fails_instead_of_scoring_zero(
        self, example: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("AZURE_OPENAI_API_KEY", "synthetic")
        (example / "clo" / "runner.py").write_text("print('not a runner result')\n")

        done = _evaluate(example)

        assert done.exit_code != 0
        assert "aggregate_metrics" not in done.stdout
