"""Per-role dynamic-prompt builders.

Each Role's user-prompt is composed of a static template (loaded from
``clo/prompts/<role>_user.md``) with per-iteration content slotted in via
``str.format_map``. The builders here are pure functions of
``(msg, IterationContext, plan)`` — no I/O beyond template lookup at
import time, no LLM calls, no agent construction.

These live alongside :mod:`clo.agents.factory`: the factory merges
*instructions* (base prompt + adapter addendum) and these builders
produce the *dynamic prompt* that gets paired with those instructions
before the agent runs. ADR-0006's RoleRunner seam wants both halves
resolved framework-side before the runner sees them, so they share a
layer.
"""

from __future__ import annotations

from importlib.resources import files
from typing import TYPE_CHECKING

# Re-export so existing callers (workflow specs) reach the helper through
# the agents-prompts façade.
from clo.models.abandon_envelope import envelope_diagnosis

if TYPE_CHECKING:
    from clo.adapters.base import AgentRole
    from clo.messages import (
        EvalOutput,
        IterationContext,
        IterationTerminal,
        RoleMessage,
        RouterOutput,
    )
    from clo.models.agents import ExperimentPlan

_PROMPTS = files("clo.prompts")
_EXPERIMENT_PLANNER_USER_TMPL = _PROMPTS.joinpath("experiment_planner_user.md").read_text()
_PATCH_PROPOSER_USER_TMPL = _PROMPTS.joinpath("patch_proposer_user.md").read_text()
_SUCCESS_EVALUATOR_USER_TMPL = _PROMPTS.joinpath("success_evaluator_user.md").read_text()
_FAILURE_EVALUATOR_USER_TMPL = _PROMPTS.joinpath("failure_evaluator_user.md").read_text()


def format_eval_details(details: dict[str, object] | None) -> str:
    if not details:
        return ""

    parts: list[str] = []

    per_field = details.get("per_field")
    if isinstance(per_field, list) and per_field:
        lines = ["Evaluation detail — per-field breakdown:"]
        for entry in per_field:
            if isinstance(entry, dict):
                f = entry.get("field", "?")
                p = entry.get("precision", 0)
                r = entry.get("recall", 0)
                f1 = entry.get("f1", 0)
                lines.append(f"  {f}: precision={p:.3f} recall={r:.3f} f1={f1:.3f}")
        parts.append("\n".join(lines))

    per_case = details.get("per_case")
    if isinstance(per_case, list) and per_case:
        lines = ["Evaluation detail — per-case breakdown:"]
        for entry in per_case:
            if isinstance(entry, dict):
                cid = entry.get("case_id", "?")
                metrics = entry.get("metrics", {})
                errors = entry.get("errors", [])
                line = f"  {cid}: {metrics}"
                if errors:
                    line += f" errors={errors}"
                lines.append(line)
        parts.append("\n".join(lines))

    return "\n\n".join(parts)


def format_prior_terminal(prior_terminal: IterationTerminal | None) -> str:
    """Render the previous iteration's terminal as a planner-orientation section.

    The run loop threads ``prior_terminal`` into the planner's dynamic
    prompt for immediate orientation (ADR-0008); the planner's full recall
    channel is the ``history_explorer`` skill. Returns ``""`` on the first
    iteration (no prior terminal) so the planner relies on that skill alone.
    """
    if prior_terminal is None:
        return ""

    # Local imports: ``agents/`` may not import ``workflow/``, but the
    # terminal types live in ``clo.messages`` alongside the role messages.
    from clo.messages import AbandonSignal, FailureEvalOutput, SuccessEvalOutput

    if isinstance(prior_terminal, SuccessEvalOutput):
        success = prior_terminal.success_analysis
        return (
            "Previous iteration outcome — SUCCESS\n"
            f"Hypothesis: {prior_terminal.plan.hypothesis}\n"
            f"Lesson: {success.lesson}\n"
            f"Summary: {success.success_summary}"
        )

    if isinstance(prior_terminal, FailureEvalOutput):
        failure = prior_terminal.failure_analysis
        revise_direction = failure.revise_direction or "(none given)"
        return (
            "Previous iteration outcome — REVISE (hypothesis abandoned)\n"
            f"Hypothesis: {prior_terminal.plan.hypothesis}\n"
            f"Diagnosis: {failure.diagnosis}\n"
            f"Revise direction: {revise_direction}"
        )

    if isinstance(prior_terminal, AbandonSignal):
        reason = prior_terminal.envelope.reason
        diagnosis = envelope_diagnosis(prior_terminal.envelope) or "(no diagnosis)"
        return (
            "Previous iteration outcome — ABANDONED\n"
            f"Hypothesis: {prior_terminal.plan.hypothesis}\n"
            f"Reason: {reason}\n"
            f"Diagnosis: {diagnosis}"
        )

    return ""


def build_experiment_planner_prompt(iteration_ctx: IterationContext) -> str:
    surface_desc = ", ".join(f"{e.id} ({e.kind}: {e.path})" for e in iteration_ctx.manifest.surface)
    best = (
        f"Current best metrics: {iteration_ctx.best_metrics}" if iteration_ctx.best_metrics else ""
    )

    if iteration_ctx.history:
        last = iteration_ctx.history[-1]
        history = (
            f"Last experiment ({last.experiment_id}): "
            f"outcome={last.outcome}, "
            f"{last.primary_metric}: {last.primary_before} -> {last.primary_after}"
            f"\nHypothesis: {last.hypothesis}"
            f"\nChange: {last.change_description}"
        )
    else:
        history = "This is the first experiment — no prior results to analyze."

    detail_breakdown = format_eval_details(iteration_ctx.baseline_eval.details)
    prior_terminal_section = format_prior_terminal(iteration_ctx.prior_terminal)

    return _EXPERIMENT_PLANNER_USER_TMPL.format_map(
        {
            "primary_metric": iteration_ctx.policy.objective.primary_metric,
            "direction": iteration_ctx.policy.objective.direction.value,
            "surface_desc": surface_desc,
            "history_section": history,
            "best_metrics_section": best,
            "detail_breakdown_section": detail_breakdown,
            "prior_terminal_section": prior_terminal_section,
        }
    )


def build_patch_proposer_prompt(plan: ExperimentPlan) -> str:
    return _PATCH_PROPOSER_USER_TMPL.format_map(
        {
            "hypothesis": plan.hypothesis,
            "target_surfaces": plan.target_surfaces,
            "change_strategy": plan.change_strategy,
            "expected_impact": plan.expected_impact,
        }
    )


def format_proposer_feedback(feedback: str) -> str:
    """Wrap critic / mechanical feedback as a proposer-facing instruction."""
    return (
        "FEEDBACK from the Check stage on your last attempt — fix these "
        "concerns and try again:\n\n" + feedback
    )


def build_success_evaluator_prompt(
    eval_output: EvalOutput, iteration_ctx: IterationContext, plan: ExperimentPlan
) -> str:
    best = (
        f"Current best metrics: {iteration_ctx.best_metrics}" if iteration_ctx.best_metrics else ""
    )
    detail_breakdown = format_eval_details(eval_output.evaluation_result.details)
    proposer = eval_output.proposer_result
    rationale = proposer.rationale if proposer else "unknown"

    return _SUCCESS_EVALUATOR_USER_TMPL.format_map(
        {
            "primary_metric": iteration_ctx.policy.objective.primary_metric,
            "direction": iteration_ctx.policy.objective.direction.value,
            "baseline_metrics": iteration_ctx.baseline_eval.aggregate_metrics,
            "best_metrics_section": best,
            "current_metrics": eval_output.evaluation_result.aggregate_metrics,
            "hypothesis": plan.hypothesis,
            "rationale": rationale,
            "detail_breakdown_section": detail_breakdown,
        }
    )


def build_failure_evaluator_prompt(
    router_output: RouterOutput,
    iteration_ctx: IterationContext,
    repair_history: list[str],
    plan: ExperimentPlan,
) -> str:
    from typing import cast

    from clo.adapters.base import PlatformAdapter

    proposer = router_output.proposer_result
    rationale = proposer.rationale if proposer else "unknown"
    runner = router_output.runner_output

    repair_history_section = ""
    if repair_history:
        attempts = "\n".join(f"  Attempt {i + 1}: {a}" for i, a in enumerate(repair_history))
        repair_history_section = f"\nPrior repair attempts:\n{attempts}"

    if runner is None:
        runner_output_section = "  (no runner output)"
    else:
        adapter = cast(PlatformAdapter, iteration_ctx.adapter)
        runner_output_section = adapter.describe_runner_output(runner)

    return _FAILURE_EVALUATOR_USER_TMPL.format_map(
        {
            "primary_metric": iteration_ctx.policy.objective.primary_metric,
            "direction": iteration_ctx.policy.objective.direction.value,
            "baseline_metrics": iteration_ctx.baseline_eval.aggregate_metrics,
            "hypothesis": plan.hypothesis,
            "rationale": rationale,
            "runner_output": runner_output_section,
            "repair_history_section": repair_history_section,
        }
    )


def build_dynamic_prompt(role: AgentRole, msg: RoleMessage, iteration_ctx: IterationContext) -> str:
    """Unified per-Role dynamic-prompt dispatcher.

    Each :class:`~clo.models.role_spec.RoleSpec`'s ``prompt_builder``
    forwards into this function so the four per-Role builder signatures
    converge on a single call shape ``(role, msg, iteration_ctx) -> str``.
    Internal dispatch on ``role`` extracts what each builder actually
    consumes (the planner only needs ``iteration_ctx``; the proposer only
    needs the plan on the inbound :class:`PlanResult` /
    :class:`RepairRequest`; the evaluators take their typed router/eval
    edge plus the plan threaded onto it).
    """
    from clo.messages import (
        EvalOutput,
        FailureEvalInput,
        PlanResult,
        RepairRequest,
        RouterOutput,
    )

    if role == "experiment_planner":
        return build_experiment_planner_prompt(iteration_ctx)
    if role == "patch_proposer":
        if isinstance(msg, (PlanResult, RepairRequest)):
            return build_patch_proposer_prompt(msg.experiment_plan)
        raise TypeError(f"patch_proposer received unexpected message type: {type(msg).__name__}")
    if role == "success_evaluator":
        if isinstance(msg, EvalOutput):
            return build_success_evaluator_prompt(msg, iteration_ctx, msg.plan)
        raise TypeError(f"success_evaluator received unexpected message type: {type(msg).__name__}")
    if role == "failure_evaluator":
        # The failure_evaluator carries a workflow-state-aware payload —
        # its executor packs the router output, plan, and repair history
        # into a ``FailureEvalInput`` carrier before calling ``drive_role``.
        if isinstance(msg, FailureEvalInput):
            return build_failure_evaluator_prompt(
                msg.router_output, iteration_ctx, msg.repair_history, msg.plan
            )
        if isinstance(msg, RouterOutput):
            return build_failure_evaluator_prompt(msg, iteration_ctx, [], _placeholder_plan())
        raise TypeError(f"failure_evaluator received unexpected message type: {type(msg).__name__}")
    raise ValueError(f"Unknown role: {role!r}")


def _placeholder_plan() -> ExperimentPlan:
    from clo.models.agents import ExperimentPlan as _ExperimentPlan

    return _ExperimentPlan(hypothesis="unknown")


__all__ = [
    "build_dynamic_prompt",
    "build_experiment_planner_prompt",
    "build_failure_evaluator_prompt",
    "build_patch_proposer_prompt",
    "build_success_evaluator_prompt",
    "envelope_diagnosis",
    "format_eval_details",
    "format_prior_terminal",
    "format_proposer_feedback",
]
