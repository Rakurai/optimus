"""One SDK conversation per iteration, through ``clo optimize`` (slice: one conversation per
iteration; R1, R3 to R6 and the acceptance example).

Every test runs the real loop and the real Claude Agent SDK CLI against the loopback stub gateway
in ``tests/scripted_run.py``, with synthetic credentials and an egress trap in place. Scores come
from the evaluator formula in ``tests/git_record_support.py`` (baseline 0.55, 7 steps 0.875).
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from click.testing import Result

from clo.core.git_ops import get_experiment_log
from tests.git_helpers import add_and_commit, init_repo
from tests.fixtures.conversation_adapter import OBJECTION
from tests.git_record_support import (
    BASELINE_SCORE,
    SEVEN_STEPS_SCORE,
    Plugin,
    both,
    branch_commits,
    commit_message,
    delete,
    experiment_branch,
    file_at,
    git,
    seed_plugin,
    steps,
    tree_files,
    worktree_paths,
    write,
)
from tests.scripted_run import (
    ScriptedRun,
    ToolWrite,
    append_policy,
    optimize_api,
    optimize_cli,
    scripted_run,
)

INVOICE = Path(__file__).parent.parent / "examples" / "invoice-extractor"
ADAPTER = "tests.fixtures.conversation_adapter:ConversationAdapter"
PROMPT = "plugin/prompts/main.md"
FILE_TOOLS = {"Read", "Write", "Edit", "Glob", "Grep", "StructuredOutput"}


def _invoice_plugin(tmp_path: Path) -> Plugin:
    """The example invoice plugin in its own repository, one iteration, with the sentinel adapter."""
    repo = tmp_path / "invoice"
    shutil.copytree(INVOICE, repo)
    manifest_path = repo / "clo" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["secrets"] = {"required": [], "optional": []}
    manifest["platform"] = ADAPTER
    manifest_path.write_text(json.dumps(manifest, indent=2))
    (repo / "clo" / "policy.yaml").write_text(
        "objective:\n  primary_metric: field_f1\n  direction: maximize\n"
        "stop_conditions:\n  max_iterations: 1\n"
    )
    init_repo(repo)
    git("config", "commit.gpgsign", "false", cwd=repo)
    git("symbolic-ref", "HEAD", "refs/heads/main", cwd=repo)
    add_and_commit("initial setup", cwd=repo)
    return Plugin(repo=repo, evaluator_calls=tmp_path / "evaluator-calls.log")


def _json(done: Result) -> dict[str, object]:
    assert done.exit_code == 0, done.stderr
    return json.loads(done.stdout)


class TestAScriptedIterationRunsAsOneConversation:
    """The acceptance example: propose, edit with file tools, a Check objection, a correction,
    evaluation feedback, a lesson; the commit holds the evaluated tree and that attempt's words."""

    TODO = "# Invoice Extraction Prompt\n\nTODO: tighten the date rule\n"
    CORRECTED = "# Invoice Extraction Prompt\n\nExtract vendor, amount, date and invoice number.\n"

    def _run(self, tmp_path: Path) -> tuple[Plugin, ScriptedRun, Result]:
        plugin = _invoice_plugin(tmp_path)
        script = {"exp-001": [ToolWrite(PROMPT, self.TODO), ToolWrite(PROMPT, self.CORRECTED)]}
        with scripted_run(
            plugin,
            script,
            hypotheses={"exp-001": ["first idea", "corrected idea"]},
            lessons={"exp-001": "invoice lesson"},
        ) as run:
            done = optimize_cli(plugin, "--run-id", "run-acc", "--output", "json")
        return plugin, run, done

    def test_the_commit_holds_the_evaluated_tree_and_the_hypothesis_and_lesson_of_that_attempt(
        self, tmp_path: Path
    ) -> None:
        plugin, _, done = self._run(tmp_path)

        result = _json(done)

        assert (result["status"], result["total_experiments"]) == ("completed", 1)
        (record,) = get_experiment_log(experiment_branch("run-acc"), cwd=plugin.repo)
        assert record.outcome == "success"
        assert (record.hypothesis, record.lesson) == ("corrected idea", "invoice lesson")
        assert file_at(plugin, record.commit_sha, PROMPT) == self.CORRECTED.rstrip("\n")
        message = commit_message(plugin, record.commit_sha)
        assert "first idea" not in message
        assert "TODO" not in message

    def test_one_conversation_carries_the_opening_the_objection_and_the_evaluation(
        self, tmp_path: Path
    ) -> None:
        _, run, _ = self._run(tmp_path)

        turns = run.turns_of("exp-001")

        assert [(t.kind, t.ordinal) for t in turns] == [
            ("opening", 1),
            ("check", 2),
            ("evaluation", 3),
        ]
        assert run.conversations == 1
        assert OBJECTION in turns[1].text
        assert "field_f1" in turns[2].text

    def test_the_conversation_edits_with_file_tools_and_has_no_shell_or_network_tool(
        self, tmp_path: Path
    ) -> None:
        _, run, _ = self._run(tmp_path)

        assert {"Write", "StructuredOutput"} <= run.tool_names() <= FILE_TOOLS
        assert run.gateway.unhandled == []

    def test_the_loop_ignores_the_environment_it_inherited(self, tmp_path: Path) -> None:
        """The run sets a Bedrock switch, a session marker and a model override in the process
        environment; every model request still reaches the stub with the synthetic credential."""
        _, run, _ = self._run(tmp_path)

        assert run.requests > 0
        keys = {r.headers.get("x-api-key") for r in run.gateway.requests}
        assert keys == {"stub-key-not-a-secret"}
        assert "inherited-model" not in run.everything_sent()


class TestAFreshConversationPerIteration:
    def test_each_iteration_opens_its_own_conversation(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=2)
        script = {"exp-001": [steps(7)], "exp-002": [steps(8)]}

        with scripted_run(plugin, script) as run:
            result = optimize_api(plugin, "run-two")

        assert result.total_experiments == 2  # noqa: PLR2004
        assert run.conversations == 2  # noqa: PLR2004
        assert run.kinds("exp-001") == ["opening", "evaluation"]
        assert run.kinds("exp-002") == ["opening", "evaluation"]


class TestAStopDecisionEndsTheRunBeforeAnyEditIsEvaluated:
    def test_stop_at_the_first_turn_ends_the_run_with_agent_stop_and_records_nothing(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=3)

        with scripted_run(plugin, {"exp-001": [steps(7)]}, stop_on=frozenset({"exp-001"})) as run:
            done = optimize_cli(plugin, "--run-id", "run-stop", "--output", "json")

        result = _json(done)
        assert (result["status"], result["stop_reason"]) == ("completed", "agent_stop")
        assert result["total_experiments"] == 0
        assert run.kinds("exp-001") == ["opening"]
        assert get_experiment_log(experiment_branch("run-stop"), cwd=plugin.repo) == []
        branch = experiment_branch("run-stop")
        seed, baseline = branch_commits(plugin, branch)
        assert "CLO-Baseline: measured" in commit_message(plugin, baseline)
        assert commit_message(plugin, seed).startswith("seed plugin")
        assert [p.resolve() for p in worktree_paths(plugin)] == [plugin.repo.resolve()]
        assert file_at(plugin, branch, "surfaces/sampler.yaml") == "steps: 20"


class TestTheCheckStageSendsObjectionsBackInTheSameConversation:
    """R4. Check caps 0 and 1 give exactly 1 and 2 attempts; exhaustion abandons."""

    STRAY = write("plugin/stray.txt", "outside the declared surface\n")

    def _abandoning_run(self, tmp_path: Path, cap: int) -> tuple[Plugin, ScriptedRun, Result]:
        plugin = seed_plugin(tmp_path / "p", max_iterations=2, max_abandoned=1)
        append_policy(plugin, f"  proposer_check_retry_cap: {cap}\n")
        with scripted_run(plugin, {"exp-001": [self.STRAY]}) as run:
            done = optimize_cli(plugin, "--run-id", "run-cap", "--output", "json")
        return plugin, run, done

    @pytest.mark.parametrize(("cap", "attempts"), [(0, 1), (1, 2)])
    def test_exhausting_the_cap_abandons_after_exactly_cap_plus_one_attempts(
        self, tmp_path: Path, cap: int, attempts: int
    ) -> None:
        plugin, run, done = self._abandoning_run(tmp_path, cap)

        _json(done)

        (record,) = get_experiment_log(experiment_branch("run-cap"), cwd=plugin.repo)
        assert record.outcome == "abandoned"
        assert record.abandon_reason == "proposer_check_burnout"
        assert record.abandon_attempts == attempts
        assert run.kinds("exp-001") == ["opening", *["check"] * (attempts - 1)]

    def test_the_framework_floor_names_the_stray_path_and_a_corrected_edit_passes(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        script = {"exp-001": [self.STRAY, both(steps(7), delete("plugin/stray.txt"))]}

        with scripted_run(plugin, script, hypotheses={"exp-001": ["stray", "fixed"]}) as run:
            done = optimize_cli(plugin, "--run-id", "run-floor", "--output", "json")

        _json(done)
        check = run.turns_of("exp-001")[1]
        assert check.kind == "check"
        assert "plugin/stray.txt" in check.text
        (record,) = get_experiment_log(experiment_branch("run-floor"), cwd=plugin.repo)
        assert (record.hypothesis, record.primary_after) == ("fixed", SEVEN_STEPS_SCORE)
        assert "plugin/stray.txt" not in tree_files(plugin, record.commit_sha)


class TestANonComparableRunGoesBackAsARepairTurn:
    """R5."""

    def test_the_runner_failure_is_described_and_a_repaired_edit_is_evaluated_and_committed(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        script = {"exp-001": [steps(0), steps(7)]}

        with scripted_run(plugin, script, hypotheses={"exp-001": ["broken", "repaired"]}) as run:
            done = optimize_cli(plugin, "--run-id", "run-fix", "--output", "json")

        _json(done)
        assert run.kinds("exp-001") == ["opening", "repair", "evaluation"]
        assert "sampler steps must be positive" in run.turns_of("exp-001")[1].text
        (record,) = get_experiment_log(experiment_branch("run-fix"), cwd=plugin.repo)
        assert (record.hypothesis, record.primary_before, record.primary_after) == (
            "repaired",
            BASELINE_SCORE,
            SEVEN_STEPS_SCORE,
        )
        assert file_at(plugin, record.commit_sha, "surfaces/sampler.yaml") == "steps: 7"

    @pytest.mark.parametrize(("cap", "attempts"), [(0, 1), (1, 2)])
    def test_exhausting_the_repair_cap_abandons_with_repair_burnout(
        self, tmp_path: Path, cap: int, attempts: int
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=2, max_abandoned=1)
        append_policy(plugin, f"  repair_attempts_cap: {cap}\n")

        with scripted_run(plugin, {"exp-001": [steps(0)]}) as run:
            done = optimize_cli(plugin, "--run-id", "run-burn", "--output", "json")

        _json(done)
        (record,) = get_experiment_log(experiment_branch("run-burn"), cwd=plugin.repo)
        assert record.outcome == "abandoned"
        assert record.abandon_reason == "repair_burnout"
        assert record.abandon_attempts == cap
        assert run.kinds("exp-001") == ["opening", *["repair"] * (attempts - 1)]
