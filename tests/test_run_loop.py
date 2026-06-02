from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.core.git_ops import add_and_commit, branch_exists, get_experiment_log, init_repo
from clo.core.plugin_context import PluginContext
from clo.core.run_loop import RunConfig, derive_run_state, optimize
from clo.models.agents import ExperimentPlan, ProposerResult, SuccessAnalysis
from clo.models.experiment import RunStatus


EVALUATOR_TEMPLATE = '''"""Trivial evaluator that returns improving metrics."""
import argparse
import json
import sys
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plugin-dir", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--policy", required=True)
    parser.add_argument("--trace-dir", required=True)
    args = parser.parse_args()

    prompt_path = Path(args.plugin_dir) / "plugin" / "prompts" / "main.md"
    content = prompt_path.read_text() if prompt_path.exists() else ""
    score = 0.80 + 0.02 * len(content.splitlines())
    score = min(score, 0.99)

    result = {
        "aggregate_metrics": {"field_f1": round(score, 4), "latency_ms": 200.0},
    }
    print(json.dumps(result))


if __name__ == "__main__":
    main()
'''


@pytest.fixture
def plugin_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "test-plugin"
    repo.mkdir()
    init_repo(repo)

    (repo / "plugin" / "prompts").mkdir(parents=True)
    (repo / "plugin" / "prompts" / "main.md").write_text("Extract fields from document.\n")
    (repo / "plugin" / "run.py").write_text("print('hello')\n")

    clo_dir = repo / "clo"
    clo_dir.mkdir()
    (clo_dir / "memory").mkdir()

    manifest = {
        "id": "test-plugin",
        "name": "Test Plugin",
        "runtime": {"type": "cli", "entrypoint": "python plugin/run.py"},
        "evaluation": {"evaluator": "clo/evaluator.py"},
        "surface": [
            {"id": "prompt.main", "kind": "prompt", "path": "plugin/prompts/main.md"},
        ],
    }
    (clo_dir / "manifest.json").write_text(json.dumps(manifest, indent=2))

    policy_yaml = """objective:
  primary_metric: field_f1
  direction: maximize

stop_conditions:
  max_iterations: 3
"""
    (clo_dir / "policy.yaml").write_text(policy_yaml)
    (clo_dir / "evaluator.py").write_text(EVALUATOR_TEMPLATE)

    add_and_commit("initial plugin setup", cwd=repo)
    return repo


def _mock_success_evaluator_client() -> MagicMock:
    """Mock client for success_evaluator: returns canned SuccessAnalysis."""
    canned = SuccessAnalysis(
        lesson="Approach worked: more structured instructions improved extraction.",
        success_summary="field_f1 improved after adding table extraction instructions.",
    )
    response = MagicMock()
    response.value = canned

    agent = MagicMock()
    agent.run = AsyncMock(return_value=response)

    client = MagicMock()
    client.as_agent.return_value = agent
    return client


def _mock_planner_client() -> MagicMock:
    """Mock client for experiment_planner: returns canned ExperimentPlan."""
    canned = ExperimentPlan(
        hypothesis="Add table structure instructions to prompt",
        target_surfaces=["prompt.main"],
        change_strategy="Add row/column preservation directives",
        expected_impact="field_f1 +0.03",
    )
    response = MagicMock()
    response.value = canned

    agent = MagicMock()
    agent.run = AsyncMock(return_value=response)

    client = MagicMock()
    client.as_agent.return_value = agent
    return client


def _mock_patcher_client(repo_path: Path) -> MagicMock:
    """Mock client for patch_proposer: writes files to worktree and returns ProposerResult."""
    iteration: list[int] = [0]

    response = MagicMock()
    response.value = ProposerResult(
        rationale="Improved prompt with table extraction",
    )

    async def mock_run(*args: Any, **kwargs: Any) -> Any:
        wt_dir = repo_path / ".clo-worktrees"
        for wt in wt_dir.iterdir():
            if wt.is_dir():
                prompt = wt / "plugin" / "prompts" / "main.md"
                n = iteration[0] + 1
                lines = ["Extract fields from document."] + [
                    f"Table extraction instruction {i + 1}." for i in range(2 * n + 1)
                ]
                prompt.write_text("\n".join(lines) + "\n")
                break
        iteration[0] += 1
        return response

    agent = MagicMock()
    agent.run = mock_run

    client = MagicMock()
    client.as_agent.return_value = agent
    return client


def _mock_memory_summarizer_client() -> MagicMock:
    """Mock client for memory_summarizer: returns a MemoryUpdate with one lesson."""
    from clo.models.agents import Lesson, MemoryUpdate

    response = MagicMock()
    response.value = MemoryUpdate(lessons=[Lesson(title="Test lesson", body="ok")])
    agent = MagicMock()
    agent.run = AsyncMock(return_value=response)
    client = MagicMock()
    client.as_agent.return_value = agent
    return client


def _patch_all_agents(plugin_repo: Path) -> tuple[Any]:
    """Return a single context manager patching get_openai_client in the factory."""
    success_eval = _mock_success_evaluator_client()
    planner = _mock_planner_client()
    patcher = _mock_patcher_client(plugin_repo)
    memory = _mock_memory_summarizer_client()

    # Generic adapter's proposer_check returns None — no critic agent is
    # spawned in the default flow (PRD #16 Slice 4).
    agent_map = {
        "success-evaluator": success_eval,
        "experiment-planner": planner,
        "patch-proposer": patcher,
        "memory-summarizer": memory,
    }

    def side_effect(deployment: str) -> MagicMock:
        client = MagicMock()

        def as_agent(**kwargs: Any) -> Any:
            name = kwargs.get("name", "")
            real_client = agent_map.get(name, planner)
            return real_client.as_agent(**kwargs)

        client.as_agent = as_agent
        return client

    return (patch("clo.role_runner.get_openai_client", side_effect=side_effect),)


class TestOptimizeLoop:
    def test_full_loop_with_mock_agents(self, plugin_repo: Path) -> None:
        (p1,) = _patch_all_agents(plugin_repo)
        with p1:
            ctx = PluginContext.load(plugin_repo)

            config = RunConfig(
                plugin_ctx=ctx,
                adapter=CLISubprocessAdapter(),
                run_id="run-test-001",
            )

            result = optimize(config)

        assert result.status == RunStatus.completed
        assert result.run_id == "run-test-001"
        assert result.total_experiments == 3
        assert result.stop_reason == "max_iterations reached (3)"

        branch = "clo/experiments/run-test-001"
        assert branch_exists(branch, cwd=plugin_repo)

        records = get_experiment_log(branch, cwd=plugin_repo)
        assert len(records) >= 1


class TestAbandonedOutcome:
    def test_max_abandoned_iterations_stops_run(self, plugin_repo: Path, tmp_path: Path) -> None:
        """All workflow iterations return Abandoned → loop stops at max_abandoned_iterations."""
        from unittest.mock import AsyncMock

        from clo.messages import IterationOutput

        # Lower the cap so the test runs quickly.
        policy_path = plugin_repo / "clo" / "policy.yaml"
        policy_path.write_text(policy_path.read_text() + "  max_abandoned_iterations: 2\n")
        add_and_commit("lower max_abandoned_iterations", cwd=plugin_repo)

        from clo.models.abandon_envelope import ProposerCheckBurnoutPayload

        async def always_abandon(_input: Any) -> IterationOutput:
            return IterationOutput(
                kind="abandoned",
                abandon_envelope=ProposerCheckBurnoutPayload(llm_prose="forced abandon"),
            )

        ctx = PluginContext.load(plugin_repo)
        config = RunConfig(
            plugin_ctx=ctx,
            adapter=CLISubprocessAdapter(),
            run_id="run-abandon-001",
        )

        with patch("clo.core.run_loop.run_iteration", new=AsyncMock(side_effect=always_abandon)):
            result = optimize(config)

        assert result.status == RunStatus.completed
        assert "max_abandoned_iterations" in result.stop_reason
        # Committed experiments stays at 0; abandons consumed the budget.
        assert result.total_experiments == 0

        branch = "clo/experiments/run-abandon-001"
        records = get_experiment_log(branch, cwd=plugin_repo)
        abandons = [r for r in records if r.outcome == "abandoned"]
        assert len(abandons) == 2
        assert all(r.abandon_reason == "proposer_check_burnout" for r in abandons)
        # CLO-Output-Dir is populated on the marker commit.
        assert all(r.output_subpath.startswith("run-abandon-001/") for r in abandons)


class TestTransientHalt:
    def test_transient_planner_failure_halts_chain(self, plugin_repo: Path) -> None:
        """A persistent transient LLM failure halts with status=aborted and
        stop_reason starting with ``transient_halt:`` — and never produces an
        abandoned commit (PRD #17 Slice 1).
        """
        from agent_framework.exceptions import ChatClientException

        from clo.core.git_ops import current_branch

        original_branch = current_branch(cwd=plugin_repo)

        def make_failing_client(deployment: str) -> MagicMock:
            agent = MagicMock()
            agent.run = AsyncMock(side_effect=ChatClientException("connection refused"))
            client = MagicMock()
            client.as_agent.return_value = agent
            return client

        ctx = PluginContext.load(plugin_repo)
        # Make retry budget tiny so the test halts quickly.
        assert ctx.policy is not None
        ctx.policy.stop_conditions.transient_retry_cap = 1

        config = RunConfig(
            plugin_ctx=ctx,
            adapter=CLISubprocessAdapter(),
            run_id="run-halt-001",
        )

        with patch("clo.role_runner.get_openai_client", side_effect=make_failing_client):
            result = optimize(config)

        assert result.status == RunStatus.aborted
        # Typed halt signal — the CLI dispatches on this field, not on
        # stop_reason text.
        assert result.halt is not None
        assert "connection refused" in result.halt.message
        assert result.total_experiments == 0
        assert result.experiments == []

        # The branch checkout should have been restored after the halt.
        assert current_branch(cwd=plugin_repo) == original_branch

        branch = "clo/experiments/run-halt-001"
        records = get_experiment_log(branch, cwd=plugin_repo)
        # No abandoned commits — transient halts must not consume budget.
        assert all(r.outcome != "abandoned" for r in records)


class TestMalformedConsumesAbandonedSlots:
    def test_persistent_planner_malformed_halts_chain(self, plugin_repo: Path) -> None:
        """Planner schema burnout halts the chain (ADR-0009).

        The planner has no upstream correction signal, so a persistently
        malformed response would just waste budget on near-identical
        retries. ``RunResult.halt`` carries a typed
        :class:`~clo.core.run_loop.RoleHalt` payload, no abandoned-
        iteration slot is consumed, and the CLI exits with code 2.
        """
        # Tight schema retry cap so the test runs quickly.
        policy_path = plugin_repo / "clo" / "policy.yaml"
        policy_path.write_text(
            policy_path.read_text() + "  max_abandoned_iterations: 2\n  schema_retry_cap: 0\n"
        )
        add_and_commit("tighten caps for malformed test", cwd=plugin_repo)

        # Planner agent always returns a response whose .value is None.
        malformed_response = MagicMock()
        malformed_response.value = None
        malformed_response.text = ""

        agent = MagicMock()
        agent.run = AsyncMock(return_value=malformed_response)
        client = MagicMock()
        client.as_agent.return_value = agent

        ctx = PluginContext.load(plugin_repo)
        config = RunConfig(
            plugin_ctx=ctx,
            adapter=CLISubprocessAdapter(),
            run_id="run-malformed-001",
        )

        with patch("clo.role_runner.get_openai_client", return_value=client):
            result = optimize(config)

        from clo.core.run_loop import RoleHalt as RoleHaltSignal

        assert result.status == RunStatus.aborted
        assert isinstance(result.halt, RoleHaltSignal)
        assert result.halt.role == "experiment_planner"
        assert result.halt.envelope.reason == "planner_malformed"

        branch = "clo/experiments/run-malformed-001"
        records = get_experiment_log(branch, cwd=plugin_repo)
        # No abandoned commits — halt does not consume the abandoned budget.
        assert [r for r in records if r.outcome == "abandoned"] == []


class TestDeriveRunState:
    def test_derive_from_committed_experiments(self, plugin_repo: Path) -> None:
        (p1,) = _patch_all_agents(plugin_repo)
        with p1:
            ctx = PluginContext.load(plugin_repo)

            config = RunConfig(
                plugin_ctx=ctx,
                adapter=CLISubprocessAdapter(),
                run_id="run-state-001",
            )
            optimize(config)

        assert ctx.policy is not None
        branch = "clo/experiments/run-state-001"
        state = derive_run_state(branch, ctx.policy, cwd=plugin_repo)

        assert state.run_id == "run-state-001"
        assert state.total_experiments == 3
        assert state.branch == branch
