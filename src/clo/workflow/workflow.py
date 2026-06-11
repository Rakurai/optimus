"""CLO optimization iteration workflow — graph builder and runner."""

from __future__ import annotations

from agent_framework import InMemoryCheckpointStorage, Workflow, WorkflowBuilder

from clo.messages import (
    IterationInput,
    IterationTerminal,
    PlanResult,
    ProposerOutput,
    RepairRequest,
    RouterOutput,
)

from .executors import (
    evaluation_executor,
    experiment_planner_executor,
    failure_evaluator_executor,
    patch_proposer_executor,
    result_router_executor,
    runner_executor,
    success_evaluator_executor,
)


def build_iteration_workflow() -> Workflow:
    """Wire the iteration graph.

    Per ADR-0010 the workflow yields one of three typed terminal messages
    (``SuccessEvalOutput`` | ``FailureEvalOutput`` | ``AbandonSignal``)
    directly from the executor that makes the final decision; there is no
    convergence/merge node. The run loop owns record construction and
    threads each terminal into the next iteration as ``prior_terminal``
    (ADR-0008).

    The proposer Role's Check stage runs inline within
    ``patch_proposer_executor`` (PRD #16 Slice 4) — there is no separate
    validator node. The proposer emits ``ProposerOutput`` to the runner on
    success or yields ``AbandonSignal`` straight to the run loop on Check
    burnout. ``PlanResult`` and ``ProposerOutput`` are typed edge predicates
    so a malformed terminal cannot accidentally advance into the next stage.
    """
    return (
        WorkflowBuilder(
            start_executor=experiment_planner_executor,
            checkpoint_storage=InMemoryCheckpointStorage(),
        )
        # Planner → proposer on success. Planner schema burnout raises
        # ``RoleHalt`` past the workflow boundary (ADR-0009); the planner
        # has no other terminal edge.
        .add_edge(
            experiment_planner_executor,
            patch_proposer_executor,
            condition=lambda msg: isinstance(msg, PlanResult),
        )
        # Proposer → runner on success. Check / schema burnout is yielded
        # as ``AbandonSignal`` from the proposer executor directly.
        .add_edge(
            patch_proposer_executor,
            runner_executor,
            condition=lambda msg: isinstance(msg, ProposerOutput),
        )
        .add_edge(runner_executor, result_router_executor)
        # Success path: comparable output → evaluation → success_evaluator
        # (yields the success terminal directly to the run loop).
        .add_edge(
            result_router_executor,
            evaluation_executor,
            condition=lambda msg: isinstance(msg, RouterOutput) and msg.comparable,
        )
        .add_edge(evaluation_executor, success_evaluator_executor)
        # Failure path: no comparable output → failure_evaluator (yields
        # the failure terminal directly, or loops back on repair).
        .add_edge(
            result_router_executor,
            failure_evaluator_executor,
            condition=lambda msg: isinstance(msg, RouterOutput) and not msg.comparable,
        )
        # Repair loop: failure_evaluator → patch_proposer (typed RepairRequest)
        .add_edge(
            failure_evaluator_executor,
            patch_proposer_executor,
            condition=lambda msg: isinstance(msg, RepairRequest),
        )
        .build()
    )


async def run_iteration(input_msg: IterationInput) -> IterationTerminal | None:
    """Run one iteration; return the workflow's typed terminal (ADR-0010)."""
    workflow = build_iteration_workflow()
    result: IterationTerminal | None = None

    async for event in workflow.run(input_msg, stream=True):
        if hasattr(event, "type") and event.type == "output":
            result = event.data

    return result
