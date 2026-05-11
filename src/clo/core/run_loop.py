from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol

from pydantic import BaseModel, Field as PydField

from clo.adapters.base import RuntimeAdapter
from clo.core.git_ops import (
    commit_experiment,
    create_branch,
    current_branch,
    branch_exists,
    experiment_branch_name,
    generate_run_id,
    get_experiment_log,
    get_head_sha,
    run_git,
)
from clo.core.isolation import cleanup_orphaned_worktrees, worktree_context
from clo.core.memory import read_failed_directions, read_lessons, write_memory_update
from clo.core.progress import ProgressEmitter, ProgressEvent
from clo.core.promotion_gate import PromotionDecision, check_global_best, evaluate_promotion
from clo.core.secrets import SecretsError, load_secrets, scope_secrets_for_plugin
from clo.core.validator import validate_candidate
from clo.llm import CostTracker, LLMCallResult, LLMConfig
from clo.models.agents import (
    ExperimentPlan,
    FailureAnalysis,
    MemoryUpdate,
    PatchResult,
    SanityRepairResult,
)
from clo.models.evaluation import EvaluationResult, ExecutionConfig
from clo.models.experiment import ExperimentDecision, ExperimentRecord, RunState, RunStatus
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


class AgentOverrides(Protocol):
    def analyze_failure(
        self, evaluation: EvaluationResult, baseline: EvaluationResult,
        history: list[ExperimentRecord], manifest: Manifest, policy: Policy, llm_config: LLMConfig,
    ) -> LLMCallResult[FailureAnalysis]: ...

    def plan_experiment(
        self, failure_analysis: FailureAnalysis, history: list[ExperimentRecord],
        manifest: Manifest, policy: Policy, lessons: str, failed_directions: str, llm_config: LLMConfig,
    ) -> LLMCallResult[ExperimentPlan]: ...

    def propose_patch(
        self, plan: ExperimentPlan, worktree_path: Path,
        manifest: Manifest, policy: Policy, llm_config: LLMConfig,
    ) -> LLMCallResult[PatchResult]: ...

    def repair_validation(
        self, errors: list, worktree_path: Path,
        manifest: Manifest, policy: Policy, llm_config: LLMConfig,
    ) -> LLMCallResult[SanityRepairResult]: ...

    def summarize_experiment(
        self, experiment: ExperimentRecord, evaluation: EvaluationResult,
        baseline: EvaluationResult, history: list[ExperimentRecord], llm_config: LLMConfig,
    ) -> LLMCallResult[MemoryUpdate]: ...


@dataclass
class RunConfig:
    manifest: Manifest
    policy: Policy
    repo_path: Path
    adapter: RuntimeAdapter
    run_id: str | None = None
    llm_config: LLMConfig = field(default_factory=LLMConfig)
    json_output: bool = False


def optimize(
    config: RunConfig,
    agents: AgentOverrides | None = None,
) -> RunResult:
    if agents is None:
        agents = _default_agents()

    run_id = config.run_id or generate_run_id()
    manifest = config.manifest
    policy = config.policy
    repo_path = config.repo_path
    adapter = config.adapter
    llm_config = config.llm_config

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

    progress.emit(ProgressEvent(
        run_id=run_id, phase="start",
        message=f"Starting optimization: primary_metric={policy.objective.primary_metric}, direction={policy.objective.direction.value}",
    ))

    exec_config = ExecutionConfig(
        policy_path=repo_path / "clo" / "policy.yaml",
        trace_dir=repo_path / "clo" / "traces",
        env=plugin_env,
    )
    baseline_eval = adapter.run_and_evaluate(repo_path, manifest, exec_config)

    progress.emit(ProgressEvent(
        run_id=run_id, phase="baseline",
        message=f"Baseline evaluation: {_format_metrics(baseline_eval, policy)}, passed={baseline_eval.passed}",
    ))

    if not baseline_eval.passed:
        run_git("checkout", original_branch, cwd=repo_path)
        return RunResult(
            run_id=run_id, status=RunStatus.aborted,
            stop_reason="Baseline evaluation failed",
        )

    cleanup_orphaned_worktrees(repo_path, active_run_id=run_id)

    history = get_experiment_log(branch, cwd=repo_path)
    best_eval = baseline_eval
    best_experiment: ExperimentRecord | None = None
    experiment_count = len(history)
    stall_count = 0

    while True:
        stop_reason = _check_stop_conditions(policy, experiment_count, stall_count, cost_tracker)
        if stop_reason:
            progress.emit(ProgressEvent(run_id=run_id, phase="stop", message=f"Stopped: {stop_reason}"))
            break

        last_eval = best_eval if best_experiment else baseline_eval

        analysis_result = agents.analyze_failure(
            last_eval, baseline_eval, history, manifest, policy, llm_config
        )
        cost_tracker.record(analysis_result)

        lessons = read_lessons(repo_path)
        failed_dirs = read_failed_directions(repo_path)

        plan_result = agents.plan_experiment(
            analysis_result.result, history, manifest, policy, lessons, failed_dirs, llm_config
        )
        cost_tracker.record(plan_result)

        plan = plan_result.result
        if plan.stop_recommendation:
            progress.emit(ProgressEvent(
                run_id=run_id, phase="stop",
                message=f"Agent recommends stop: {plan.stop_reason}",
            ))
            stop_reason = plan.stop_reason or "Agent recommended stop"
            break

        exp_id = f"exp-{experiment_count + 1:03d}"
        progress.emit(ProgressEvent(
            run_id=run_id, experiment_id=exp_id, phase="hypothesis",
            message=f"Hypothesis: {plan.hypothesis}",
        ))

        baseline_ref = get_head_sha(cwd=repo_path)

        with worktree_context(repo_path, branch, f"wt-{run_id}-{exp_id}") as worktree:
            patch_result = agents.propose_patch(plan, worktree, manifest, policy, llm_config)
            cost_tracker.record(patch_result)

            wt_exec_config = ExecutionConfig(
                policy_path=worktree / "clo" / "policy.yaml",
                trace_dir=worktree / "clo" / "traces",
                env=plugin_env,
            )

            errors = validate_candidate(worktree, manifest, policy, adapter, baseline_ref)

            if errors:
                progress.emit(ProgressEvent(
                    run_id=run_id, experiment_id=exp_id, phase="validation",
                    message=f"Validation failed ({len(errors)} errors), attempting repair...",
                ))
                repair_result = agents.repair_validation(
                    errors, worktree, manifest, policy, llm_config
                )
                cost_tracker.record(repair_result)

                errors = validate_candidate(worktree, manifest, policy, adapter, baseline_ref)
                if errors:
                    progress.emit(ProgressEvent(
                        run_id=run_id, experiment_id=exp_id, phase="validation",
                        message="Repair failed, discarding candidate.",
                    ))
                    continue

            progress.emit(ProgressEvent(
                run_id=run_id, experiment_id=exp_id, phase="evaluation",
                message="Validating... ok. Evaluating...",
            ))

            eval_result = adapter.run_and_evaluate(worktree, manifest, wt_exec_config)

        experiment_count += 1

        if not eval_result.passed:
            record = _commit_and_record(
                repo_path=repo_path, run_id=run_id, exp_id=exp_id,
                decision=ExperimentDecision.failed, plan=plan, patch=patch_result.result,
                primary_metric=policy.objective.primary_metric,
                baseline_eval=best_eval, current_eval=eval_result,
                failure_summary=eval_result.failure_summary or "Evaluation did not pass",
            )
            history.append(record)
            stall_count += 1
            progress.emit(ProgressEvent(
                run_id=run_id, experiment_id=exp_id, phase="result",
                message=f"failed — {eval_result.failure_summary or 'execution error'}",
            ))
        else:
            promotion = evaluate_promotion(eval_result, best_eval, policy)

            if promotion.promoted:
                decision = ExperimentDecision.promoted
                stall_count = 0
                if check_global_best(eval_result, best_eval, policy):
                    best_eval = eval_result
                msg = f"{_format_metrics(eval_result, policy)} promoted"
            else:
                decision = ExperimentDecision.rejected
                stall_count += 1
                msg = f"{_format_metrics(eval_result, policy)} rejected — {promotion.reason}"

            record = _commit_and_record(
                repo_path=repo_path, run_id=run_id, exp_id=exp_id,
                decision=decision, plan=plan, patch=patch_result.result,
                primary_metric=policy.objective.primary_metric,
                baseline_eval=best_eval if decision == ExperimentDecision.rejected else baseline_eval,
                current_eval=eval_result,
            )
            history.append(record)

            if decision == ExperimentDecision.promoted:
                best_experiment = record

            progress.emit(ProgressEvent(
                run_id=run_id, experiment_id=exp_id, phase="result", message=msg,
            ))

        mem_result = agents.summarize_experiment(
            record, eval_result, baseline_eval, history, llm_config
        )
        cost_tracker.record(mem_result)
        write_memory_update(repo_path, mem_result.result)
        run_git("add", "-A", cwd=repo_path)
        run_git("commit", "--allow-empty", "-m", f"clo: update memory after {exp_id}", cwd=repo_path)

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

    best: ExperimentRecord | None = None
    best_primary: float | None = None
    stall = 0
    direction = policy.objective.direction.value

    for record in history:
        if record.decision == ExperimentDecision.promoted and record.primary_after is not None:
            if best_primary is None:
                best = record
                best_primary = record.primary_after
                stall = 0
            elif (direction == "maximize" and record.primary_after > best_primary) or \
                 (direction == "minimize" and record.primary_after < best_primary):
                best = record
                best_primary = record.primary_after
                stall = 0
            else:
                stall += 1
        else:
            stall += 1

    run_id = history[0].run_id if history else ""
    remaining = policy.stop_conditions.max_iterations - len(history) if policy.stop_conditions.max_iterations else None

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


def _commit_and_record(
    *,
    repo_path: Path,
    run_id: str,
    exp_id: str,
    decision: ExperimentDecision,
    plan: ExperimentPlan,
    patch: PatchResult,
    primary_metric: str,
    baseline_eval: EvaluationResult,
    current_eval: EvaluationResult,
    failure_summary: str | None = None,
) -> ExperimentRecord:
    primary_before = baseline_eval.aggregate_metrics.get(primary_metric)
    primary_after = current_eval.aggregate_metrics.get(primary_metric)

    sha = commit_experiment(
        run_id=run_id,
        experiment_id=exp_id,
        decision=decision,
        hypothesis=plan.hypothesis,
        change_description=patch.change_description,
        primary_metric=primary_metric,
        primary_before=primary_before,
        primary_after=primary_after,
        metrics_before=baseline_eval.aggregate_metrics,
        metrics_after=current_eval.aggregate_metrics,
        failure_summary=failure_summary,
        cwd=repo_path,
    )

    return ExperimentRecord(
        run_id=run_id,
        experiment_id=exp_id,
        decision=decision,
        hypothesis=plan.hypothesis,
        change_description=patch.change_description,
        primary_metric=primary_metric,
        primary_before=primary_before,
        primary_after=primary_after,
        metrics_before=baseline_eval.aggregate_metrics,
        metrics_after=current_eval.aggregate_metrics,
        commit_sha=sha,
    )


def _format_metrics(eval_result: EvaluationResult, policy: Policy) -> str:
    primary = policy.objective.primary_metric
    val = eval_result.aggregate_metrics.get(primary)
    if val is not None:
        return f"{primary}={val}"
    return str(eval_result.aggregate_metrics)


def _default_agents() -> AgentOverrides:
    from clo.agents.failure_analyst import analyze_failure
    from clo.agents.experiment_planner import plan_experiment
    from clo.agents.patch_proposer import propose_patch
    from clo.agents.sanity_repair import repair_validation
    from clo.agents.memory_summarizer import summarize_experiment

    class DefaultAgents:
        def analyze_failure(self, *args, **kwargs):  # type: ignore[no-untyped-def]
            return analyze_failure(*args, **kwargs)

        def plan_experiment(self, *args, **kwargs):  # type: ignore[no-untyped-def]
            return plan_experiment(*args, **kwargs)

        def propose_patch(self, *args, **kwargs):  # type: ignore[no-untyped-def]
            return propose_patch(*args, **kwargs)

        def repair_validation(self, *args, **kwargs):  # type: ignore[no-untyped-def]
            return repair_validation(*args, **kwargs)

        def summarize_experiment(self, *args, **kwargs):  # type: ignore[no-untyped-def]
            return summarize_experiment(*args, **kwargs)

    return DefaultAgents()  # type: ignore[return-value]
