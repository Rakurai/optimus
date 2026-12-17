"""One iteration as one experimenter conversation.

The conversation edits the candidate worktree with file tools; this module drives the turns around
it: opening, the Check stage and its ``check`` turns, the runner and its ``repair`` turns, then
evaluation and the ``evaluation`` turn. Every piece of feedback the conversation receives is built
by :func:`~clo.core.release.release`. The terminal is one of the existing run-loop terminal types
or an :class:`AgentStop`. :class:`~clo.core.conversation.TurnFailed` propagates to the run loop.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from clo.adapters.base import PlatformAdapter
from clo.core.abandon_envelope import ProposerCheckBurnoutPayload, RepairBurnoutPayload
from clo.core.audit import AuditLog
from clo.core.conversation import Conversation, TurnFailed, open_conversation
from clo.core.endpoint import Endpoint
from clo.core.git_ops import (
    get_diff_stat,
    get_diff_text,
    snapshot_surface,
    verify_measured_surface,
)
from clo.core.proposer_precheck import (
    check_surface_compliance,
    check_syntax,
    resolve_effective_surface,
)
from clo.core.release import (
    CheckFeedback,
    EvaluationFeedback,
    OpeningFeedback,
    PriorExperiment,
    Released,
    RepairFeedback,
    SurfaceItem,
    release,
)
from clo.messages import AbandonSignal, IterationInput, IterationTerminal, SuccessEvalOutput
from clo.models.abandon_envelope import RoleMalformedPayload, RoleMalformedReason
from clo.models.agents import ExperimentPlan, FailureAnalysis, ProposerResult, SuccessAnalysis
from clo.models.conversation import CheckContext, CheckObjection, TurnReply
from clo.models.evaluation import ConstraintStatus, ExecutionConfig, RunnerOutput
from clo.models.experiment import ExperimentRecord


@dataclass(frozen=True)
class AgentStop:
    """The conversation chose to stop: no further change is worth trying."""


class _Malformed(Exception):  # noqa: N818 - internal control flow
    """The turn ended without a usable reply; the iteration abandons."""

    def __init__(self, reason: RoleMalformedReason, detail: str) -> None:
        super().__init__(detail)
        self.reason: RoleMalformedReason = reason
        self.detail = detail


async def _send(
    conversation: Conversation,
    feedback: Released,
    reason: RoleMalformedReason = "proposer_malformed",
) -> TurnReply:
    """Send a turn; a missing or malformed reply becomes :class:`_Malformed`, a halt propagates."""
    try:
        return await conversation.send(feedback)
    except TurnFailed as exc:
        if exc.halt_kind is None:
            raise _Malformed(reason, str(exc)) from exc
        raise


def _proposal(reply: TurnReply) -> str | None:
    """The hypothesis of a proposing reply, or ``None`` when the conversation chose to stop."""
    if reply.stop:
        return None
    if not reply.hypothesis.strip():
        raise _Malformed("proposer_malformed", "the reply has an empty hypothesis")
    return reply.hypothesis


def _parent(
    inp: IterationInput,
) -> tuple[dict[str, float], dict[str, ConstraintStatus]]:
    """Metrics and constraints of the measured parent the iteration starts from."""
    for record in inp.history:
        if record.commit_sha and record.commit_sha == inp.baseline_ref:
            return record.metrics_after, record.constraints
    return inp.baseline_eval.aggregate_metrics, dict(inp.baseline_eval.constraints)


def _prior(record: ExperimentRecord) -> PriorExperiment:
    return PriorExperiment(
        hypothesis=record.hypothesis,
        outcome=record.outcome,
        metrics=record.metrics_after,
        constraints=record.constraints,
        lesson=record.lesson,
    )


def _opening(inp: IterationInput, adapter: PlatformAdapter) -> OpeningFeedback:
    metrics, constraints = _parent(inp)
    surface = [
        SurfaceItem(id=s.id, kind=s.kind, path=s.path, description=s.description)
        for s in resolve_effective_surface(inp.manifest, inp.policy)
    ]
    return OpeningFeedback(
        primary_metric=inp.policy.objective.primary_metric,
        direction=inp.policy.objective.direction.value,
        constraint_names=list(constraints),
        surface=surface,
        parent_metrics=metrics,
        parent_constraints=constraints,
        prior_experiments=[_prior(r) for r in inp.history],
        prompt_fragment=adapter.prompt_fragment(),
    )


def _check_stage(
    inp: IterationInput, adapter: PlatformAdapter, attempt: int
) -> list[CheckObjection]:
    """The framework floor and the unchanged-candidate rejection, then the adapter's ``check``."""
    worktree = inp.worktree_path
    changed = get_diff_stat(cwd=worktree, baseline=inp.baseline_ref)
    floor = [
        f"{e.path}: {e.message}"
        for e in check_surface_compliance(changed, resolve_effective_surface(inp.manifest, inp.policy))
    ]
    for rel in changed:
        floor.extend(f"{rel}: {e.message}" for e in check_syntax(worktree / rel))
    if floor:
        return [CheckObjection(severity="high", message=m) for m in floor]
    if not changed:
        return [
            CheckObjection(
                severity="high",
                message="The candidate is unchanged from the measured parent. Edit a file in "
                "the optimization surface to test your hypothesis.",
            )
        ]
    context = CheckContext(
        worktree_path=worktree,
        manifest=inp.manifest,
        policy=inp.policy,
        run_id=inp.run_id,
        experiment_id=inp.experiment_id,
        attempt=attempt,
    )
    diff = get_diff_text(cwd=worktree, baseline=inp.baseline_ref)
    return list(adapter.check(diff, context))


def _verify(inp: IterationInput, measured: str, when: str) -> None:
    verify_measured_surface(
        inp.worktree_path,
        inp.manifest.surface,
        parent=inp.baseline_ref,
        measured=measured,
        when=when,
    )


def _check_burnout(objections: list[CheckObjection], attempts: int) -> AbandonSignal:
    counts: dict[str, int] = {}
    for objection in objections:
        counts[objection.severity] = counts.get(objection.severity, 0) + 1
    return AbandonSignal(
        envelope=ProposerCheckBurnoutPayload(
            objections=objections, objection_counts=counts, proposer_attempts=attempts
        )
    )


def _execute(
    inp: IterationInput, adapter: PlatformAdapter, policy: bytes, attempt_id: str
) -> RunnerOutput:
    """One real platform execution with its own policy copy and its own unclaimed output."""
    experiment_dir = cast(Path, inp.experiment_dir)
    with tempfile.TemporaryDirectory(prefix="clo-policy-") as tmp:
        policy_path = Path(tmp) / "policy.yaml"
        policy_path.write_bytes(policy)
        config = ExecutionConfig(
            project_dir=inp.repo_path,
            run_id=inp.run_id,
            experiment_id=inp.experiment_id,
            attempt_id=attempt_id,
            experiment_dir=experiment_dir,
            output_dir=experiment_dir / attempt_id,
            policy_path=policy_path,
            trace_dir=inp.worktree_path / "clo" / "traces",
            env={},
        )
        return adapter.run(inp.worktree_path, inp.manifest, config)


async def run_conversation_iteration(
    inp: IterationInput, *, endpoint: Endpoint, audit: AuditLog
) -> IterationTerminal | AgentStop:
    """Run one iteration as one conversation on the candidate worktree ``inp.worktree_path``."""
    adapter = cast(PlatformAdapter, inp.adapter)
    stop = inp.policy.stop_conditions
    if inp.experiment_dir is None:
        raise ValueError("An optimization iteration needs its experiment directory")
    async with open_conversation(
        inp.worktree_path,
        endpoint=endpoint,
        optimizer=inp.policy.optimizer,
        audit=audit,
        experiment_id=inp.experiment_id,
        surface=resolve_effective_surface(inp.manifest, inp.policy),
    ) as conversation:
        try:
            return await _drive(
                conversation, inp, adapter, stop.proposer_check_retry_cap, stop.repair_attempts_cap
            )
        except _Malformed as exc:
            return AbandonSignal(
                envelope=RoleMalformedPayload(reason=exc.reason, last_raw_output=exc.detail)
            )


async def _drive(
    conversation: Conversation,
    inp: IterationInput,
    adapter: PlatformAdapter,
    check_cap: int,
    repair_cap: int,
) -> IterationTerminal | AgentStop:
    policy = (inp.worktree_path / "clo" / "policy.yaml").read_bytes()
    reply = await _send(conversation, release(_opening(inp, adapter)))
    surface = inp.manifest.surface
    checked = 0
    executions = 0
    repairs = 0
    while True:
        hypothesis = _proposal(reply)
        if hypothesis is None:
            return AgentStop()
        checks = 0
        while True:
            checked += 1
            objections = _check_stage(inp, adapter, checked)
            if not objections:
                break
            if checks >= check_cap:
                return _check_burnout(objections, checks + 1)
            checks += 1
            reply = await _send(conversation, release(CheckFeedback(objections=objections)))
            hypothesis = _proposal(reply)
            if hypothesis is None:
                return AgentStop()

        executions += 1
        attempt_id = f"attempt-{executions}"
        measured = snapshot_surface(inp.worktree_path, surface, parent=inp.baseline_ref)
        output = _execute(inp, adapter, policy, attempt_id)
        _verify(inp, measured, "during the runner")
        if adapter.has_comparable_output(output):
            break
        if repairs >= repair_cap:
            return AbandonSignal(
                envelope=RepairBurnoutPayload(
                    final_failure=FailureAnalysis(diagnosis="", repair_target="repair"),
                    repair_attempts=repairs,
                )
            )
        repairs += 1
        failure = adapter.describe_runner_output(output)
        reply = await _send(conversation, release(RepairFeedback(runner_failure=failure)))

    result = adapter.evaluate(output, inp.worktree_path, inp.manifest)
    _verify(inp, measured, "during evaluation")
    lesson_reply = await _send(
        conversation,
        release(
            EvaluationFeedback(
                metrics=result.aggregate_metrics,
                constraints=dict(result.constraints),
                evidence_ref=result.evidence_ref,
            )
        ),
        "lesson_malformed",
    )
    _verify(inp, measured, "while the lesson was written")
    if not lesson_reply.lesson.strip():
        raise _Malformed("lesson_malformed", "the reply has an empty lesson")
    return SuccessEvalOutput(
        success_analysis=SuccessAnalysis(lesson=lesson_reply.lesson, success_summary=""),
        proposer_result=ProposerResult(rationale=""),
        evaluation_result=result,
        plan=ExperimentPlan(hypothesis=hypothesis),
        surface_tree=measured,
        attempt_id=attempt_id,
    )
