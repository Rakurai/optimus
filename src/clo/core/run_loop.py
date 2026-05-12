from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, Field as PydField

from clo.adapters.base import RuntimeAdapter
from clo.core.git_ops import (
    commit_experiment,
    create_branch,
    current_branch,
    branch_exists,
    derive_best_experiment,
    derive_stall_count,
    experiment_branch_name,
    generate_run_id,
    get_experiment_log,
    get_head_sha,
    run_git,
)
from clo.core.isolation import cleanup_orphaned_worktrees, worktree_context
from clo.core.memory import write_memory_update
from clo.core.progress import ProgressEmitter, ProgressEvent
from clo.core.secrets import SecretsError, load_secrets, scope_secrets_for_plugin
from clo.core.validator import validate_candidate
from clo.llm import CostTracker
from clo.models.evaluation import ExecutionConfig
from clo.models.experiment import ExperimentRecord, RunState, RunStatus
from clo.models.manifest import Manifest
from clo.models.policy import Policy


class RunResult(BaseModel):
    run_id: str
    status: RunStatus
    stop_reason: str = ""
    total_experiments: int = 0
    best_experiment: ExperimentRecord | None = None
    best_metrics: dict[str, float] = PydField(default_factory=dict)
    total_cost_usd: float = 0.0
    experiments: list[ExperimentRecord] = PydField(default_factory=list)


@dataclass
class RunConfig:
    manifest: Manifest
    policy: Policy
    repo_path: Path
    adapter: RuntimeAdapter
    run_id: str | None = None
    json_output: bool = False


def optimize(
    config: RunConfig,
) -> RunResult:
    """Placeholder — will be rewritten in Phase 5 as a workflow graph."""
    run_id = config.run_id or generate_run_id()
    manifest = config.manifest
    policy = config.policy
    repo_path = config.repo_path
    adapter = config.adapter

    progress = ProgressEmitter(json_mode=config.json_output)
    cost_tracker = CostTracker()

    try:
        secrets = load_secrets(manifest)
    except SecretsError as e:
        return RunResult(run_id=run_id, status=RunStatus.aborted, stop_reason=str(e))

    plugin_env = scope_secrets_for_plugin(secrets, manifest)

    branch = experiment_branch_name(run_id)
    original_branch = current_branch(cwd=repo_path)

    if not branch_exists(branch, cwd=repo_path):
        create_branch(branch, cwd=repo_path)
        policy_path = repo_path / "clo" / "policy.yaml"
        if policy_path.exists():
            run_git("add", str(policy_path), cwd=repo_path)
            run_git("commit", "--allow-empty", "-m", f"clo: start run {run_id}", cwd=repo_path)
    else:
        run_git("checkout", branch, cwd=repo_path)

    progress.emit(
        ProgressEvent(
            run_id=run_id,
            phase="start",
            message=f"Starting optimization: primary_metric={policy.objective.primary_metric}",
        )
    )

    exec_config = ExecutionConfig(
        policy_path=repo_path / "clo" / "policy.yaml",
        trace_dir=repo_path / "clo" / "traces",
        env=plugin_env,
    )
    baseline_eval = adapter.run_and_evaluate(repo_path, manifest, exec_config)

    progress.emit(
        ProgressEvent(
            run_id=run_id,
            phase="baseline",
            message=f"Baseline evaluation: passed={baseline_eval.passed}",
        )
    )

    if not baseline_eval.passed:
        run_git("checkout", original_branch, cwd=repo_path)
        return RunResult(
            run_id=run_id,
            status=RunStatus.aborted,
            stop_reason="Baseline evaluation failed",
        )

    cleanup_orphaned_worktrees(repo_path, active_run_id=run_id)

    history = get_experiment_log(branch, cwd=repo_path)
    best_eval = baseline_eval
    best_experiment: ExperimentRecord | None = None
    experiment_count = len(history)
    stall_count = 0

    from clo.agents.failure_analyst import mock_analyze_failure
    from clo.agents.experiment_planner import mock_plan_experiment
    from clo.agents.patch_proposer import mock_propose_patch
    from clo.agents.memory_summarizer import mock_summarize_experiment

    while True:
        stop_reason = _check_stop_conditions(policy, experiment_count, stall_count, cost_tracker)
        if stop_reason:
            progress.emit(
                ProgressEvent(run_id=run_id, phase="stop", message=f"Stopped: {stop_reason}")
            )
            break

        last_eval = best_eval if best_experiment else baseline_eval

        mock_analyze_failure(evaluation=last_eval, baseline=baseline_eval)

        plan = mock_plan_experiment()

        if plan.stop_recommendation:
            stop_reason = plan.stop_reason or "Agent recommended stop"
            break

        exp_id = f"exp-{experiment_count + 1:03d}"
        progress.emit(
            ProgressEvent(
                run_id=run_id,
                experiment_id=exp_id,
                phase="hypothesis",
                message=f"Hypothesis: {plan.hypothesis}",
            )
        )

        baseline_ref = get_head_sha(cwd=repo_path)

        with worktree_context(repo_path, branch, f"wt-{run_id}-{exp_id}") as worktree:
            patch_result = mock_propose_patch(plan, worktree, manifest)

            wt_exec_config = ExecutionConfig(
                policy_path=worktree / "clo" / "policy.yaml",
                trace_dir=worktree / "clo" / "traces",
                env=plugin_env,
            )

            errors = validate_candidate(worktree, manifest, policy, adapter, baseline_ref)
            if errors:
                progress.emit(
                    ProgressEvent(
                        run_id=run_id,
                        experiment_id=exp_id,
                        phase="validation",
                        message=f"Validation failed ({len(errors)} errors), discarding.",
                    )
                )
                continue

            eval_result = adapter.run_and_evaluate(worktree, manifest, wt_exec_config)

        experiment_count += 1

        primary_metric = policy.objective.primary_metric
        primary_before = best_eval.aggregate_metrics.get(primary_metric)
        primary_after = eval_result.aggregate_metrics.get(primary_metric)

        passed = eval_result.passed and _is_improvement(
            primary_before, primary_after, policy.objective.direction.value
        )

        sha = commit_experiment(
            run_id=run_id,
            experiment_id=exp_id,
            passed=passed,
            hypothesis=plan.hypothesis,
            change_description=patch_result.change_description,
            primary_metric=primary_metric,
            primary_before=primary_before,
            primary_after=primary_after,
            metrics_before=best_eval.aggregate_metrics,
            metrics_after=eval_result.aggregate_metrics,
            cwd=repo_path,
        )

        record = ExperimentRecord(
            run_id=run_id,
            experiment_id=exp_id,
            passed=passed,
            hypothesis=plan.hypothesis,
            change_description=patch_result.change_description,
            primary_metric=primary_metric,
            primary_before=primary_before,
            primary_after=primary_after,
            metrics_before=best_eval.aggregate_metrics,
            metrics_after=eval_result.aggregate_metrics,
            commit_sha=sha,
        )
        history.append(record)

        if passed:
            best_eval = eval_result
            best_experiment = record
            stall_count = 0
        else:
            stall_count += 1

        mem_update = mock_summarize_experiment(record)
        write_memory_update(repo_path, mem_update)
        run_git("add", "-A", cwd=repo_path)
        run_git(
            "commit", "--allow-empty", "-m", f"clo: update memory after {exp_id}", cwd=repo_path
        )

    run_git("checkout", original_branch, cwd=repo_path)

    return RunResult(
        run_id=run_id,
        status=RunStatus.completed,
        stop_reason=stop_reason or "",
        total_experiments=experiment_count,
        best_experiment=best_experiment,
        best_metrics=best_eval.aggregate_metrics if best_experiment else {},
        total_cost_usd=cost_tracker.total_cost_usd,
        experiments=history,
    )


def derive_run_state(branch: str, policy: Policy, *, cwd: Path) -> RunState:
    history = get_experiment_log(branch, cwd=cwd)
    best = derive_best_experiment(history, policy)
    stall = derive_stall_count(history, policy)

    run_id = history[0].run_id if history else ""
    remaining = (
        policy.stop_conditions.max_iterations - len(history)
        if policy.stop_conditions.max_iterations
        else None
    )

    return RunState(
        run_id=run_id,
        status=RunStatus.running,
        branch=branch,
        total_experiments=len(history),
        best_experiment=best,
        best_metrics=best.metrics_after if best else {},
        iterations_remaining=remaining,
        stall_count=stall,
    )


def _is_improvement(before: float | None, after: float | None, direction: str) -> bool:
    if before is None or after is None:
        return False
    if direction == "maximize":
        return after > before
    return after < before


def _check_stop_conditions(
    policy: Policy, experiment_count: int, stall_count: int, cost_tracker: CostTracker
) -> str | None:
    sc = policy.stop_conditions

    if sc.max_iterations and experiment_count >= sc.max_iterations:
        return f"max_iterations reached ({sc.max_iterations})"

    if sc.no_improvement_after and stall_count >= sc.no_improvement_after:
        return f"no_improvement_after reached ({sc.no_improvement_after} consecutive)"

    if sc.budget_exceeded_usd and cost_tracker.total_cost_usd >= sc.budget_exceeded_usd:
        return f"budget_exceeded_usd ({sc.budget_exceeded_usd})"

    return None
