"""What may start a candidate execution (#101 R2 to R4), through ``clo optimize``.

Every test runs the real loop and the real Claude Agent SDK CLI against the loopback stub gateway
in ``tests/scripted_run.py`` with synthetic credentials and the egress trap. The plugin's runner is
wrapped to log each execution, so a test counts how many candidate executions happened and shows
that a rejected edit started none. Scores come from the evaluator formula in
``tests/git_record_support.py`` (baseline 0.55, 7 steps 0.875).

An edit applied by an in-process step bypasses the conversation's file tools, as a shell command
or a hook would; the Check stage must catch it independently of the permission rules.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from importlib.metadata import EntryPoint
from pathlib import Path

import pytest
from click.testing import Result
from typer.testing import CliRunner

import clo.adapters.registry as registry
from clo.cli.app import app
from clo.core.git_ops import add_and_commit, get_experiment_log
from clo.models.abandon_envelope import ProposerCheckBurnoutPayload
from clo.models.experiment import ExperimentRecord
from tests.fixtures.conversation_adapter import FRAGMENT, OBJECTION
from tests.fixtures.platform_adapters import HIGH, LOW, MEDIUM
from tests.git_record_support import (
    BASELINE_SCORE,
    SEVEN_STEPS_SCORE,
    Plugin,
    both,
    delete,
    experiment_branch,
    file_at,
    git,
    seed_plugin,
    steps,
    write,
)
from tests.scripted_run import append_policy, optimize_cli, scripted_run

MODULE = "tests.fixtures.platform_adapters"
CONVERSATION = "tests.fixtures.conversation_adapter:ConversationAdapter"
EXTRA = "surfaces/extra.yaml"
SAMPLER = "surfaces/sampler.yaml"
TODO_NOTE = write("surfaces/note.yaml", "# TODO: tune cfg\n")


def nothing(_worktree: Path) -> None:
    """A proposing step that leaves the candidate exactly as the measured parent."""


def _json(done: Result) -> dict[str, object]:
    assert done.exit_code == 0, done.stderr
    return json.loads(done.stdout)


def _platform(plugin: Plugin, platform: str | None, **changes: object) -> None:
    path = plugin.repo / "clo" / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest["platform"] = platform
    manifest.update(changes)
    path.write_text(json.dumps(manifest, indent=2))
    add_and_commit("select platform", cwd=plugin.repo)


def _count_executions(plugin: Plugin, log: Path) -> Callable[[], int]:
    """Make the plugin's runner log every execution; return the count of candidate executions
    (those in an experiment worktree), which leaves out the baseline measurement."""
    runner = plugin.repo / "clo" / "runner.py"
    logger = f"import sys as _s\nopen({str(log)!r}, 'a').write(' '.join(_s.argv) + '\\n')\n"
    runner.write_text(logger + runner.read_text())
    add_and_commit("log executions", cwd=plugin.repo)

    def executions() -> int:
        if not log.exists():
            return 0
        return sum(1 for line in log.read_text().splitlines() if "-exp-" in line)

    return executions


def _only_record(plugin: Plugin, run_id: str) -> ExperimentRecord:
    (record,) = get_experiment_log(experiment_branch(run_id), cwd=plugin.repo)
    return record


def _plugin(tmp_path: Path, *, cap: int | None = None, max_abandoned: int = 1) -> Plugin:
    plugin = seed_plugin(tmp_path / "p", max_iterations=1, max_abandoned=max_abandoned)
    if cap is not None:
        append_policy(plugin, f"  proposer_check_retry_cap: {cap}\n")
    return plugin


def _narrowed_plugin(tmp_path: Path, *, cap: int) -> Plugin:
    """Two file entries in the manifest; the policy narrows the editable surface to the sampler."""
    plugin = _plugin(tmp_path, cap=cap)
    _platform(
        plugin,
        None,
        surface=[
            {"id": "sampler", "kind": "yaml_config", "path": SAMPLER},
            {"id": "extra", "kind": "yaml_config", "path": EXTRA},
        ],
    )
    append_policy(plugin, "surface_constraints:\n  allowed_ids:\n    - sampler\n")
    return plugin


class TestAnEditOutsideThePolicyNarrowedSurfaceNeverExecutes:
    """R3: the floor uses the effective surface, not the manifest's, and runs before the platform
    Check. Red until the floor applies the policy's narrowing."""

    RESTORE_EXTRA = write(EXTRA, "lora: none\n")

    def test_a_manifest_file_the_policy_excludes_is_objected_to_and_a_corrected_edit_executes(
        self, tmp_path: Path
    ) -> None:
        plugin = _narrowed_plugin(tmp_path, cap=1)
        executions = _count_executions(plugin, tmp_path / "runs.log")
        excluded = write(EXTRA, "lora: edited\n")
        script = {"exp-001": [excluded, both(self.RESTORE_EXTRA, steps(7))]}

        with scripted_run(plugin, script, hypotheses={"exp-001": ["excluded", "fixed"]}) as run:
            done = optimize_cli(plugin, "--run-id", "run-narrow", "--output", "json")

        _json(done)
        assert run.kinds("exp-001") == ["opening", "check", "evaluation"]
        assert EXTRA in run.turns_of("exp-001")[1].text
        assert executions() == 1
        record = _only_record(plugin, "run-narrow")
        assert (record.hypothesis, record.primary_after) == ("fixed", SEVEN_STEPS_SCORE)
        assert file_at(plugin, record.commit_sha, EXTRA) == "lora: none"

    def test_exhausting_the_budget_on_an_excluded_edit_abandons_without_executing(
        self, tmp_path: Path
    ) -> None:
        plugin = _narrowed_plugin(tmp_path, cap=0)
        executions = _count_executions(plugin, tmp_path / "runs.log")

        with scripted_run(plugin, {"exp-001": [write(EXTRA, "lora: edited\n")]}) as run:
            done = optimize_cli(plugin, "--run-id", "run-narrow-0", "--output", "json")

        _json(done)
        record = _only_record(plugin, "run-narrow-0")
        assert (record.outcome, record.abandon_reason) == ("abandoned", "proposer_check_burnout")
        assert run.kinds("exp-001") == ["opening"]
        assert executions() == 0


class TestInvalidSyntaxNeverExecutes:
    """R3, preserved: syntax is checked by the framework before the platform Check."""

    def test_an_invalid_yaml_edit_is_objected_to_and_nothing_runs_until_it_is_fixed(
        self, tmp_path: Path
    ) -> None:
        plugin = _plugin(tmp_path, cap=1)
        executions = _count_executions(plugin, tmp_path / "runs.log")
        script = {"exp-001": [write(SAMPLER, "steps: [7\n"), steps(7)]}

        with scripted_run(plugin, script) as run:
            done = optimize_cli(plugin, "--run-id", "run-syntax", "--output", "json")

        _json(done)
        assert run.kinds("exp-001") == ["opening", "check", "evaluation"]
        assert "sampler.yaml" in run.turns_of("exp-001")[1].text
        assert executions() == 1


class TestAnUnchangedCandidateIsACorrectableCheckRejection:
    """R3. Red until an unchanged candidate is objected to instead of executed."""

    def test_an_unchanged_candidate_is_sent_back_and_a_real_edit_then_executes_once(
        self, tmp_path: Path
    ) -> None:
        plugin = _plugin(tmp_path, cap=1)
        executions = _count_executions(plugin, tmp_path / "runs.log")

        with scripted_run(
            plugin,
            {"exp-001": [nothing, steps(7)]},
            hypotheses={"exp-001": ["no change", "real change"]},
        ) as run:
            done = optimize_cli(plugin, "--run-id", "run-same", "--output", "json")

        _json(done)
        assert run.kinds("exp-001") == ["opening", "check", "evaluation"]
        assert executions() == 1
        record = _only_record(plugin, "run-same")
        assert (record.hypothesis, record.primary_after) == ("real change", SEVEN_STEPS_SCORE)

    @pytest.mark.parametrize(("cap", "attempts"), [(0, 1), (1, 2)])
    def test_an_unchanged_candidate_shares_the_check_budget_and_never_executes(
        self, tmp_path: Path, cap: int, attempts: int
    ) -> None:
        plugin = _plugin(tmp_path, cap=cap)
        executions = _count_executions(plugin, tmp_path / "runs.log")

        with scripted_run(plugin, {"exp-001": [nothing]}) as run:
            done = optimize_cli(plugin, "--run-id", "run-same-cap", "--output", "json")

        _json(done)
        record = _only_record(plugin, "run-same-cap")
        assert (record.outcome, record.abandon_reason) == ("abandoned", "proposer_check_burnout")
        assert isinstance(record.abandon_envelope, ProposerCheckBurnoutPayload)
        assert record.abandon_envelope.proposer_attempts == attempts
        assert run.kinds("exp-001") == ["opening", *["check"] * (attempts - 1)]
        assert executions() == 0

    def test_a_real_edit_that_leaves_the_score_unchanged_is_still_executed_and_measured(
        self, tmp_path: Path
    ) -> None:
        plugin = _plugin(tmp_path, cap=0)
        executions = _count_executions(plugin, tmp_path / "runs.log")

        with scripted_run(plugin, {"exp-001": [write("surfaces/note.yaml", "note: 1\n")]}) as run:
            done = optimize_cli(plugin, "--run-id", "run-flat", "--output", "json")

        _json(done)
        record = _only_record(plugin, "run-flat")
        assert record.outcome != "abandoned"
        assert (record.primary_before, record.primary_after) == (BASELINE_SCORE, BASELINE_SCORE)
        assert run.kinds("exp-001") == ["opening", "evaluation"]
        assert executions() == 1

    def test_explicit_standalone_evaluation_of_an_unchanged_plugin_still_runs(
        self, tmp_path: Path
    ) -> None:
        plugin = _plugin(tmp_path)

        done = CliRunner(mix_stderr=False).invoke(
            app, ["evaluate", "--plugin-dir", str(plugin.repo), "--output", "json"]
        )

        assert done.exit_code == 0, done.stderr
        assert json.loads(done.stdout)["aggregate_metrics"]["score"] == BASELINE_SCORE


class TestPlatformObjectionsBlockAndAreDeliveredTogether:
    """R4. The delivery and blocking tests keep behavior the loop already has."""

    def test_every_allowed_objection_arrives_in_one_check_turn(self, tmp_path: Path) -> None:
        plugin = _plugin(tmp_path, cap=1)
        _platform(plugin, f"{MODULE}:SeveritiesAdapter")
        executions = _count_executions(plugin, tmp_path / "runs.log")
        script = {"exp-001": [both(steps(5), TODO_NOTE), both(delete("surfaces/note.yaml"), steps(7))]}

        with scripted_run(plugin, script) as run:
            done = optimize_cli(plugin, "--run-id", "run-together", "--output", "json")

        _json(done)
        assert run.kinds("exp-001") == ["opening", "check", "evaluation"]
        check = run.turns_of("exp-001")[1].text
        assert all(text in check for text in (HIGH, MEDIUM, LOW))
        assert executions() == 1

    def test_a_low_severity_objection_alone_blocks_execution(self, tmp_path: Path) -> None:
        plugin = _plugin(tmp_path, cap=1)
        _platform(plugin, f"{MODULE}:SeveritiesAdapter")
        executions = _count_executions(plugin, tmp_path / "runs.log")
        nit = both(steps(5), write("surfaces/note.yaml", "# NIT\n"))
        script = {"exp-001": [nit, both(delete("surfaces/note.yaml"), steps(7))]}

        with scripted_run(plugin, script) as run:
            done = optimize_cli(plugin, "--run-id", "run-low", "--output", "json")

        _json(done)
        assert run.kinds("exp-001") == ["opening", "check", "evaluation"]
        assert LOW in run.turns_of("exp-001")[1].text
        assert HIGH not in run.turns_of("exp-001")[1].text
        assert executions() == 1

    def test_the_retry_count_resets_after_a_platform_repair(self, tmp_path: Path) -> None:
        """Cap 1 allows one retry per objection round: an objection before the repair and another
        after it both get their retry."""
        plugin = _plugin(tmp_path, cap=1)
        _platform(plugin, CONVERSATION)
        executions = _count_executions(plugin, tmp_path / "runs.log")
        script = {
            "exp-001": [
                both(steps(5), TODO_NOTE),
                both(delete("surfaces/note.yaml"), steps(0)),
                both(steps(5), TODO_NOTE),
                both(delete("surfaces/note.yaml"), steps(7)),
            ]
        }

        with scripted_run(plugin, script) as run:
            done = optimize_cli(plugin, "--run-id", "run-reset", "--output", "json")

        _json(done)
        assert run.kinds("exp-001") == ["opening", "check", "repair", "check", "evaluation"]
        assert [t.text.count(OBJECTION) for t in run.turns_of("exp-001")] == [0, 1, 0, 1, 0]
        assert executions() == 2
        assert _only_record(plugin, "run-reset").primary_after == SEVEN_STEPS_SCORE

    def test_exhausting_the_budget_abandons_and_the_rejected_edit_never_executes(
        self, tmp_path: Path
    ) -> None:
        plugin = _plugin(tmp_path, cap=1)
        _platform(plugin, CONVERSATION)
        executions = _count_executions(plugin, tmp_path / "runs.log")

        with scripted_run(plugin, {"exp-001": [both(steps(7), TODO_NOTE)]}) as run:
            done = optimize_cli(plugin, "--run-id", "run-exhaust", "--output", "json")

        _json(done)
        record = _only_record(plugin, "run-exhaust")
        assert (record.outcome, record.abandon_reason) == ("abandoned", "proposer_check_burnout")
        assert isinstance(record.abandon_envelope, ProposerCheckBurnoutPayload)
        assert record.abandon_envelope.proposer_attempts == 2
        assert run.kinds("exp-001") == ["opening", "check"]
        assert executions() == 0


class TestTraceAndOutputFilesStayOutOfTheCandidateDiff:
    """R4: after a repair the worktree holds the runner's trace and output; the second Check must
    see neither, whether or not the plugin ignores them."""

    @pytest.mark.parametrize("ignored", [False, True])
    def test_the_second_check_passes_after_a_repair_that_left_trace_and_output_files(
        self, tmp_path: Path, ignored: bool
    ) -> None:
        plugin = _plugin(tmp_path, cap=0)
        _platform(plugin, f"{MODULE}:ArtifactWatchAdapter")
        if ignored:
            (plugin.repo / ".gitignore").write_text("clo/traces/\nclo/output/\n")
            add_and_commit("ignore run artifacts", cwd=plugin.repo)

        with scripted_run(plugin, {"exp-001": [steps(0), steps(7)]}) as run:
            done = optimize_cli(plugin, "--run-id", "run-artifacts", "--output", "json")

        _json(done)
        assert run.kinds("exp-001") == ["opening", "repair", "evaluation"]
        record = _only_record(plugin, "run-artifacts")
        assert record.outcome != "abandoned"
        assert git("ls-tree", "-r", "--name-only", record.commit_sha, cwd=plugin.repo).count(
            "clo/traces"
        ) == 0


class TestTheSelectedPlatformsGuidanceAndCheckReachTheConversation:
    """R2: the actual guidance reaches the opening and the platform's Check changes the edit, by
    entry point as well as by explicit module and class; its own settings reach its Check."""

    def test_an_entry_point_platform_shapes_the_opening_and_corrects_the_edit(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        point = EntryPoint(
            name="conversation",
            value="tests.fixtures.conversation_adapter:ConversationAdapter",
            group="clo.platforms",
        )
        monkeypatch.setattr(registry, "entry_points", lambda group: [point])
        plugin = _plugin(tmp_path, cap=1)
        _platform(plugin, "conversation")
        script = {"exp-001": [both(steps(5), TODO_NOTE), both(delete("surfaces/note.yaml"), steps(7))]}

        with scripted_run(plugin, script) as run:
            done = optimize_cli(plugin, "--run-id", "run-ep", "--output", "json")

        _json(done)
        turns = run.turns_of("exp-001")
        assert FRAGMENT in turns[0].text
        assert OBJECTION in turns[1].text
        record = _only_record(plugin, "run-ep")
        assert "note.yaml" not in git(
            "ls-tree", "-r", "--name-only", record.commit_sha, cwd=plugin.repo
        )

    def test_platform_owned_settings_reach_the_platforms_check(self, tmp_path: Path) -> None:
        plugin = _plugin(tmp_path, cap=1)
        _platform(plugin, f"{MODULE}:ConfiguredCheck", platform_config={"endpoint": "edge-7"})
        append_policy(plugin, "platform_policy:\n  temperature: 0.3\n")
        script = {"exp-001": [both(steps(5), TODO_NOTE), both(delete("surfaces/note.yaml"), steps(7))]}

        with scripted_run(plugin, script) as run:
            done = optimize_cli(plugin, "--run-id", "run-settings", "--output", "json")

        _json(done)
        assert "TEMP=0.3 ENDPOINT=edge-7" in run.turns_of("exp-001")[1].text
