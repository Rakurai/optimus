"""The conversation iteration through ``optimize(RunConfig(..., iteration="conversation"))``.

Python-API twins of the acceptance cases in ``tests/test_conversation_loop.py``, on the scripted
stub gateway of ``tests/scripted_run.py`` with synthetic credentials and the egress trap in place.
Scores come from the evaluator formula in ``tests/git_record_support.py``.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from clo.core.git_ops import add_and_commit, get_experiment_log, init_repo
from clo.core.run_loop import ConversationHalt
from clo.models.abandon_envelope import ProposerCheckBurnoutPayload, RepairBurnoutPayload
from clo.models.experiment import CompletionReason, RunStatus
from tests.fixtures.conversation_adapter import OBJECTION
from tests.git_record_support import (
    BASELINE_SCORE,
    SEVEN_STEPS_SCORE,
    Plugin,
    both,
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
    ToolWrite,
    append_policy,
    configure_optimizer,
    optimize_api,
    scripted_run,
)

INVOICE = Path(__file__).parent.parent / "examples" / "invoice-extractor"
ADAPTER = "tests.fixtures.conversation_adapter:ConversationAdapter"
PROMPT = "plugin/prompts/main.md"
STRAY = write("plugin/stray.txt", "outside the declared surface\n")


def _invoice_plugin(tmp_path: Path) -> Plugin:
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


class TestAScriptedIterationRunsAsOneConversation:
    TODO = "# Invoice Extraction Prompt\n\nTODO: tighten the date rule\n"
    CORRECTED = "# Invoice Extraction Prompt\n\nExtract vendor, amount, date and invoice number.\n"

    def test_the_commit_holds_the_evaluated_tree_and_the_words_of_the_last_attempt(
        self, tmp_path: Path
    ) -> None:
        plugin = _invoice_plugin(tmp_path)
        script = {"exp-001": [ToolWrite(PROMPT, self.TODO), ToolWrite(PROMPT, self.CORRECTED)]}

        with scripted_run(
            plugin,
            script,
            hypotheses={"exp-001": ["first idea", "corrected idea"]},
            lessons={"exp-001": "invoice lesson"},
        ) as run:
            result = optimize_api(plugin, "run-acc")

        assert (result.status, result.total_experiments) == (RunStatus.completed, 1)
        (record,) = get_experiment_log(experiment_branch("run-acc"), cwd=plugin.repo)
        assert record.outcome == "success"
        assert (record.hypothesis, record.lesson) == ("corrected idea", "invoice lesson")
        assert file_at(plugin, record.commit_sha, PROMPT) == self.CORRECTED.rstrip("\n")
        message = commit_message(plugin, record.commit_sha)
        assert "first idea" not in message
        assert "TODO" not in message
        turns = run.turns_of("exp-001")
        assert [(t.kind, t.ordinal) for t in turns] == [
            ("opening", 1),
            ("check", 2),
            ("evaluation", 3),
        ]
        assert OBJECTION in turns[1].text
        assert "field_f1" in turns[2].text
        assert run.conversations == 1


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


class TestAnAgentStop:
    def test_a_stop_at_the_first_turn_ends_the_run_and_records_nothing(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=3)

        with scripted_run(plugin, {"exp-001": [steps(7)]}, stop_on=frozenset({"exp-001"})) as run:
            result = optimize_api(plugin, "run-stop")

        assert (result.status, result.stop_reason) == (RunStatus.completed, "agent_stop")
        assert result.completion_reason is CompletionReason.converged
        assert result.total_experiments == 0
        assert run.kinds("exp-001") == ["opening"]
        assert get_experiment_log(experiment_branch("run-stop"), cwd=plugin.repo) == []
        assert [p.resolve() for p in worktree_paths(plugin)] == [plugin.repo.resolve()]


class TestTheCheckStage:
    @pytest.mark.parametrize(("cap", "attempts"), [(0, 1), (1, 2)])
    def test_exhausting_the_cap_abandons_after_exactly_cap_plus_one_attempts(
        self, tmp_path: Path, cap: int, attempts: int
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=2, max_abandoned=1)
        append_policy(plugin, f"  proposer_check_retry_cap: {cap}\n")

        with scripted_run(plugin, {"exp-001": [STRAY]}) as run:
            optimize_api(plugin, "run-cap")

        (record,) = get_experiment_log(experiment_branch("run-cap"), cwd=plugin.repo)
        assert record.outcome == "abandoned"
        assert record.abandon_reason == "proposer_check_burnout"
        assert isinstance(record.abandon_envelope, ProposerCheckBurnoutPayload)
        assert record.abandon_envelope.proposer_attempts == attempts
        assert run.kinds("exp-001") == ["opening", *["check"] * (attempts - 1)]

    def test_the_floor_names_the_stray_path_and_a_corrected_edit_passes(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)

        with scripted_run(
            plugin, {"exp-001": [STRAY, both(steps(7), delete("plugin/stray.txt"))]},
            hypotheses={"exp-001": ["stray", "fixed"]}
        ) as run:
            optimize_api(plugin, "run-floor")

        check = run.turns_of("exp-001")[1]
        assert check.kind == "check"
        assert "plugin/stray.txt" in check.text
        (record,) = get_experiment_log(experiment_branch("run-floor"), cwd=plugin.repo)
        assert (record.hypothesis, record.primary_after) == ("fixed", SEVEN_STEPS_SCORE)
        assert "plugin/stray.txt" not in tree_files(plugin, record.commit_sha)


class TestARepair:
    def test_a_non_comparable_run_is_repaired_then_evaluated_and_committed(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)

        with scripted_run(
            plugin,
            {"exp-001": [steps(0), steps(7)]},
            hypotheses={"exp-001": ["broken", "repaired"]},
        ) as run:
            optimize_api(plugin, "run-fix")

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
            optimize_api(plugin, "run-burn")

        (record,) = get_experiment_log(experiment_branch("run-burn"), cwd=plugin.repo)
        assert record.outcome == "abandoned"
        assert record.abandon_reason == "repair_burnout"
        assert isinstance(record.abandon_envelope, RepairBurnoutPayload)
        assert record.abandon_envelope.repair_attempts == cap
        assert run.kinds("exp-001") == ["opening", *["repair"] * (attempts - 1)]


class TestAConversationThatNeverAnswers:
    def test_a_turn_without_a_structured_reply_halts_the_run_and_consumes_no_slot(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=2, max_abandoned=1)
        configure_optimizer(plugin, "turn_max_turns: 2")

        with scripted_run(plugin, {"exp-001": [steps(7)]}, never_structured=True):
            result = optimize_api(plugin, "run-halt")

        assert result.status is RunStatus.aborted
        assert result.completion_reason is CompletionReason.halted
        assert isinstance(result.halt, ConversationHalt)
        assert result.halt.halt_kind == "unclassified"
        assert result.total_experiments == 0
        assert get_experiment_log(experiment_branch("run-halt"), cwd=plugin.repo) == []
