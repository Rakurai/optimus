"""The conversation loop's opening turn and its three seams, through ``clo optimize``
(R2, R7 to R10 of the slice: one conversation per iteration).

The model is the scripted stub in ``tests/scripted_run.py``. Scores follow the evaluator formula
in ``tests/git_record_support.py`` (7 steps 0.875) or the verdicts written in each script
(``tests/constraint_support.py``).
"""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import Result

from clo.core.git_ops import get_experiment_log
from tests.git_helpers import add_and_commit
from tests.constraint_support import seed_constrained, state, state_text
from tests.fixtures.conversation_adapter import (
    DETAILS,
    FRAGMENT,
    OBJECTION,
    RUNNER_FAILURE,
)
from tests.git_record_support import (
    SEVEN_STEPS_SCORE,
    Plugin,
    both,
    branch_commits,
    delete,
    experiment_branch,
    git,
    seed_plugin,
    steps,
    tree_files,
    worktree_paths,
    write,
)
from tests.scripted_run import (
    ScriptedRun,
    configure_optimizer,
    optimize_cli,
    scripted_run,
)

CONVERSATION_ADAPTER = "tests.fixtures.conversation_adapter:ConversationAdapter"
CONTRACT_ONLY_ADAPTER = "tests.fixtures.conversation_adapter:ContractOnlyAdapter"
FILE_TOOLS = {"Read", "Write", "Edit", "Glob", "Grep", "StructuredOutput"}
TWO = 2
REQUEST_BOUND = 4


def _manifest(plugin: Plugin, **changes: object) -> None:
    path = plugin.repo / "clo" / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest.update(changes)
    path.write_text(json.dumps(manifest, indent=2))
    add_and_commit("adjust manifest", cwd=plugin.repo)


def _stderr_errors(done: Result) -> list[dict[str, object]]:
    return [
        json.loads(line)
        for line in done.stderr.splitlines()
        if line.startswith("{") and '"code"' in line
    ]


def _run(plugin: Plugin, run_id: str) -> Result:
    return optimize_cli(plugin, "--run-id", run_id, "--output", "json")


class TestTheOpeningTurnCarriesWhatTheConversationNeeds:
    """R2: goal, surface, the measured parent's released result, prior experiments, the adapter's
    fragment. The conversation has no history tool."""

    def _two_iterations(self, tmp_path: Path) -> ScriptedRun:
        plugin = seed_constrained(
            tmp_path / "p", state_text(0.4, quality="passed"), max_iterations=2
        )
        _manifest(
            plugin,
            platform=CONVERSATION_ADAPTER,
            surface=[
                {
                    "id": "sampler.config",
                    "kind": "yaml_config",
                    "path": "surfaces",
                    "directory": True,
                    "description": "Sampler knobs the experimenter may edit",
                }
            ],
        )
        script = {
            "exp-001": [state(0.9, "ev-a", quality="passed")],
            "exp-002": [state(0.95, quality="passed")],
        }
        with scripted_run(
            plugin,
            script,
            hypotheses={"exp-001": ["first hypothesis"], "exp-002": ["second hypothesis"]},
            lessons={"exp-001": "first lesson"},
        ) as run:
            done = _run(plugin, "run-open")
        assert done.exit_code == 0, done.stderr
        return run

    def test_the_first_opening_turn_names_the_goal_the_surface_the_parent_and_the_fragment(
        self, tmp_path: Path
    ) -> None:
        opening = self._two_iterations(tmp_path).turns_of("exp-001")[0]

        assert opening.kind == "opening"
        for expected in (
            "score",
            "maximize",
            "quality",
            "0.4",
            "sampler.config",
            "Sampler knobs the experimenter may edit",
            FRAGMENT,
        ):
            assert expected in opening.text

    def test_the_second_opening_turn_projects_the_first_experiment(self, tmp_path: Path) -> None:
        opening = self._two_iterations(tmp_path).turns_of("exp-002")[0]

        for expected in ("first hypothesis", "first lesson", "measured", "0.9"):
            assert expected in opening.text

    def test_each_iteration_opens_a_fresh_conversation_and_none_has_a_history_tool(
        self, tmp_path: Path
    ) -> None:
        run = self._two_iterations(tmp_path)

        assert run.conversations == TWO
        assert [t.ordinal for t in run.turns] == [1, 2, 1, 2]
        assert run.tool_names() <= FILE_TOOLS


class TestTheEndpointIsChosenFromPolicyAtOnePoint:
    """R7."""

    def test_policy_settings_choose_the_url_model_and_credential_over_the_environment(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        env = {"ANTHROPIC_BASE_URL": "http://127.0.0.1:9", "CUSTOM_KEY_VAR": "custom-key"}

        with scripted_run(plugin, {"exp-001": [steps(7)]}, env=env) as run:
            configure_optimizer(
                plugin,
                f"base_url: {run.gateway.url}",
                "model: stub-model-x",
                "api_key_env: CUSTOM_KEY_VAR",
            )
            done = _run(plugin, "run-endpoint")

        assert done.exit_code == 0, done.stderr
        requests = run.gateway.requests
        assert {r.headers.get("x-api-key") for r in requests} == {"custom-key"}
        assert {r.body.get("model") for r in requests} == {"stub-model-x"}

    def test_a_hosted_configuration_is_refused_before_anything_is_recorded(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        configure_optimizer(plugin, "hosted: true")

        with scripted_run(plugin, {"exp-001": [steps(7)]}) as run:
            done = _run(plugin, "run-hosted")

        assert done.exit_code == 1
        assert [e["code"] for e in _stderr_errors(done)] == ["ENDPOINT_UNSUPPORTED"]
        assert git("branch", "--list", "clo/experiments/*", cwd=plugin.repo) == ""
        assert run.requests == 0

    def test_a_missing_credential_variable_is_refused_by_name_before_anything_is_recorded(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        configure_optimizer(plugin, "api_key_env: UNSET_KEY_VARIABLE")

        with scripted_run(plugin, {"exp-001": [steps(7)]}) as run:
            done = _run(plugin, "run-nokey")

        assert done.exit_code == 1
        (error,) = _stderr_errors(done)
        assert error["code"] == "ENDPOINT_UNCONFIGURED"
        assert "UNSET_KEY_VARIABLE" in str(error["message"])
        assert git("branch", "--list", "clo/experiments/*", cwd=plugin.repo) == ""
        assert run.requests == 0

    def test_the_conversations_transcript_is_not_kept(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        scratch = tmp_path / "config-parent"
        scratch.mkdir()
        configure_optimizer(plugin, f"config_dir: {scratch}")

        with scripted_run(plugin, {"exp-001": [steps(7)]}) as run:
            done = _run(plugin, "run-transcript")

        assert done.exit_code == 0, done.stderr
        assert run.requests > 0
        assert list(scratch.iterdir()) == []


class TestEveryPieceOfFeedbackPassesTheReleaseFunction:
    """R8: Check objections, the runner-failure description and the evaluation result reach the
    conversation; the evaluation result's private ``details`` never does."""

    def test_objection_failure_description_and_numbers_are_forwarded_and_details_is_not(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=2)
        _manifest(plugin, platform=CONVERSATION_ADAPTER)
        todo = both(steps(5), write("surfaces/note.yaml", "# TODO: tune cfg\n"))
        script = {
            "exp-001": [todo, both(delete("surfaces/note.yaml"), steps(0)), steps(7)],
            "exp-002": [steps(6)],
        }

        with scripted_run(plugin, script) as run:
            done = _run(plugin, "run-release")

        assert done.exit_code == 0, done.stderr
        turns = run.turns_of("exp-001")
        assert [t.kind for t in turns] == ["opening", "check", "repair", "evaluation"]
        assert OBJECTION in turns[1].text
        assert RUNNER_FAILURE in turns[2].text
        assert str(SEVEN_STEPS_SCORE) in turns[3].text
        assert DETAILS not in run.everything_sent()


class TestEveryModelCallPassesTheAuditHook:
    """R9: one record per model call in the run's log, never committed, no content."""

    def _audited_run(self, tmp_path: Path) -> tuple[Plugin, ScriptedRun, list[dict[str, object]]]:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        with scripted_run(
            plugin,
            {"exp-001": [steps(7)]},
            hypotheses={"exp-001": ["audit hypothesis"]},
            lessons={"exp-001": "audit lesson"},
        ) as run:
            done = _run(plugin, "run-audit")
        assert done.exit_code == 0, done.stderr
        log = plugin.repo / "clo" / "output" / "run-audit" / "audit.jsonl"
        return plugin, run, [json.loads(line) for line in log.read_text().splitlines()]

    def test_one_record_per_turn_with_run_experiment_role_endpoint_outcome_and_duration(
        self, tmp_path: Path
    ) -> None:
        _, run, records = self._audited_run(tmp_path)

        assert len(records) == len(run.turns) == TWO
        for record in records:
            assert set(record) == {
                "run_id",
                "experiment_id",
                "role",
                "endpoint",
                "outcome",
                "duration_seconds",
            }
            assert (record["run_id"], record["experiment_id"]) == ("run-audit", "exp-001")
            assert (record["role"], record["endpoint"]) == ("experimenter", "default")
            assert record["outcome"] == "completed"
            assert isinstance(record["duration_seconds"], int | float)

    def test_the_log_holds_no_prompt_response_or_file_content_and_is_never_committed(
        self, tmp_path: Path
    ) -> None:
        plugin, run, _ = self._audited_run(tmp_path)
        text = (plugin.repo / "clo" / "output" / "run-audit" / "audit.jsonl").read_text()

        for content in ("audit hypothesis", "audit lesson", "steps: 7", "maximize"):
            assert content not in text
        assert all(turn.text not in text for turn in run.turns)
        branch = experiment_branch("run-audit")
        assert all("audit.jsonl" not in " ".join(tree_files(plugin, sha)) for sha in
                   branch_commits(plugin, branch))


class TestTheTurnLimitReachesTheSdk:
    """R10: a model that never returns its structured output is stopped by the policy's turn
    limit. Classifying that ending is a later slice's."""

    def test_a_turn_limit_of_two_ends_a_model_that_keeps_working(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1, max_abandoned=1)
        configure_optimizer(plugin, "turn_max_turns: 2")

        with scripted_run(plugin, {"exp-001": [steps(7)]}, never_structured=True) as run:
            _run(plugin, "run-limit")

        assert 1 <= run.requests <= REQUEST_BOUND
        records = get_experiment_log(experiment_branch("run-limit"), cwd=plugin.repo)
        assert [r.outcome for r in records if r.outcome != "abandoned"] == []
        assert [p.resolve() for p in worktree_paths(plugin)] == [plugin.repo.resolve()]


class TestAnAdapterBuiltOnlyAgainstThePublishedContractRuns:
    """R10: nothing in the loop depends on the Role-era hooks."""

    def test_an_adapter_without_context_provider_role_runner_or_post_process_completes(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        _manifest(plugin, platform=CONTRACT_ONLY_ADAPTER)

        with scripted_run(plugin, {"exp-001": [steps(7)]}) as run:
            done = _run(plugin, "run-contract")

        assert done.exit_code == 0, done.stderr
        (record,) = get_experiment_log(experiment_branch("run-contract"), cwd=plugin.repo)
        assert (record.outcome, record.primary_after) == ("measured", SEVEN_STEPS_SCORE)
        assert run.kinds("exp-001") == ["opening", "evaluation"]
