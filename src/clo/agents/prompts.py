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

from clo.core.abandon_envelope import (
    AbandonedEnvelope,
    ProposerCheckBurnoutPayload,
    RepairBurnoutPayload,
    RoleMalformedPayload,
)

if TYPE_CHECKING:
    from clo.messages import (
        AbandonSignal,
        EvalOutput,
        FailureEvalOutput,
        IterationContext,
        RouterOutput,
        SuccessEvalOutput,
    )
    from clo.models.agents import ExperimentPlan

_PROMPTS = files("clo.prompts")
_EXPERIMENT_PLANNER_USER_TMPL = _PROMPTS.joinpath("experiment_planner_user.md").read_text()
_PATCH_PROPOSER_USER_TMPL = _PROMPTS.joinpath("patch_proposer_user.md").read_text()
_SUCCESS_EVALUATOR_USER_TMPL = _PROMPTS.joinpath("success_evaluator_user.md").read_text()
_FAILURE_EVALUATOR_USER_TMPL = _PROMPTS.joinpath("failure_evaluator_user.md").read_text()
_MEMORY_SUCCESS_USER_TMPL = _PROMPTS.joinpath("memory_summarizer_success_user.md").read_text()
_MEMORY_REVISE_USER_TMPL = _PROMPTS.joinpath("memory_summarizer_revise_user.md").read_text()
_MEMORY_ABANDONED_USER_TMPL = _PROMPTS.joinpath("memory_summarizer_abandoned_user.md").read_text()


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

    return _EXPERIMENT_PLANNER_USER_TMPL.format_map(
        {
            "primary_metric": iteration_ctx.policy.objective.primary_metric,
            "direction": iteration_ctx.policy.objective.direction.value,
            "surface_desc": surface_desc,
            "history_section": history,
            "best_metrics_section": best,
            "detail_breakdown_section": detail_breakdown,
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


def envelope_diagnosis(envelope: AbandonedEnvelope) -> str:
    """Render an abandon envelope as the free-prose ``diagnosis`` field that
    the memory-summarizer prompt and the deterministic fallback marker use.

    Each variant of the discriminated union owns slightly different fields;
    this helper centralizes that rendering so callers never reach into the
    union directly.
    """
    if isinstance(envelope, ProposerCheckBurnoutPayload):
        return envelope.llm_prose
    if isinstance(envelope, RepairBurnoutPayload):
        return envelope.final_failure.diagnosis
    if isinstance(envelope, RoleMalformedPayload):
        snippet = envelope.last_raw_output[:200].replace("\n", " ").strip()
        return (
            f"{envelope.reason}: no parseable output (raw: {snippet})"
            if snippet
            else f"{envelope.reason}: no parseable output."
        )
    return ""


def build_memory_summarizer_prompt(
    msg: SuccessEvalOutput | FailureEvalOutput | AbandonSignal,
    iteration_ctx: IterationContext,
    plan: ExperimentPlan,
) -> str:
    """Render the per-outcome user-prompt for the memory_summarizer agent.

    The outcome (success/revise/abandoned) is implicit in ``msg``'s type and
    in the rendered prompt's contents — there is no separate per-outcome
    context-provider class. A single ``IterationContextProvider`` wraps
    whichever string this returns.
    """
    from clo.messages import AbandonSignal, FailureEvalOutput, SuccessEvalOutput

    direction = iteration_ctx.policy.objective.direction.value
    primary_metric = iteration_ctx.policy.objective.primary_metric

    if isinstance(msg, SuccessEvalOutput):
        proposer = msg.proposer_result
        return _MEMORY_SUCCESS_USER_TMPL.format_map(
            {
                "primary_metric": primary_metric,
                "direction": direction,
                "baseline_metrics": iteration_ctx.baseline_eval.aggregate_metrics,
                "result_metrics": msg.evaluation_result.aggregate_metrics,
                "hypothesis": plan.hypothesis,
                "rationale": proposer.rationale if proposer else "",
                "lesson": msg.success_analysis.lesson,
                "success_summary": msg.success_analysis.success_summary,
            }
        )

    if isinstance(msg, FailureEvalOutput):
        proposer = msg.proposer_result
        analysis = msg.failure_analysis
        return _MEMORY_REVISE_USER_TMPL.format_map(
            {
                "primary_metric": primary_metric,
                "direction": direction,
                "baseline_metrics": iteration_ctx.baseline_eval.aggregate_metrics,
                "hypothesis": plan.hypothesis,
                "rationale": proposer.rationale if proposer else "",
                "diagnosis": analysis.diagnosis,
                "revise_direction": analysis.revise_direction or analysis.diagnosis,
            }
        )

    assert isinstance(msg, AbandonSignal)
    # AbandonSignal — derive a free-prose diagnosis from the typed envelope.
    return _MEMORY_ABANDONED_USER_TMPL.format_map(
        {
            "reason": msg.envelope.reason,
            "diagnosis": envelope_diagnosis(msg.envelope) or "(no diagnosis)",
        }
    )
