"""CLO optimization iteration workflow — graph builder and runner."""

from __future__ import annotations

from agent_framework import InMemoryCheckpointStorage, Workflow, WorkflowBuilder

from clo.messages import (
    AbandonSignal,
    FailureEvalOutput,
    IterationInput,
    IterationOutput,
    PlanResult,
    ProposerOutput,
    RepairRequest,
    RouterOutput,
    SuccessEvalOutput,
)

from .executors import (
    evaluation_executor,
    experiment_planner_executor,
    failure_evaluator_executor,
    memory_summarizer_executor,
    patch_proposer_executor,
    result_router_executor,
    runner_executor,
    success_evaluator_executor,
)


def build_iteration_workflow() -> Workflow:
    """Wire the iteration graph.

    The proposer Role's Check stage runs inline within ``patch_proposer_executor``
    (PRD #16 Slice 4) — there is no separate validator node. The proposer
    emits ``ProposerOutput`` to the runner on success or ``AbandonSignal``
    straight to memory on Check burnout.

    Each LLM role can also emit an ``AbandonSignal`` directly to the memory
    summarizer when its schema-retry loop burns out (PRD #17 Slice 2). The
    proposer's ``ProposerOutput`` and the planner's ``PlanResult`` are typed
    edge predicates so a malformed ``AbandonSignal`` cannot accidentally
    advance into the next stage.
    """
    return (
        WorkflowBuilder(
            start_executor=experiment_planner_executor,
            checkpoint_storage=InMemoryCheckpointStorage(),
        )
        # Planner → proposer on success; planner → memory on schema burnout.
        .add_edge(
            experiment_planner_executor,
            patch_proposer_executor,
            condition=lambda msg: isinstance(msg, PlanResult),
        )
        .add_edge(
            experiment_planner_executor,
            memory_summarizer_executor,
            condition=lambda msg: isinstance(msg, AbandonSignal),
        )
        # Proposer → runner on success; proposer → memory on Check burnout.
        .add_edge(
            patch_proposer_executor,
            runner_executor,
            condition=lambda msg: isinstance(msg, ProposerOutput),
        )
        .add_edge(
            patch_proposer_executor,
            memory_summarizer_executor,
            condition=lambda msg: isinstance(msg, AbandonSignal),
        )
        .add_edge(runner_executor, result_router_executor)
        # Success path: comparable output → evaluation → success_evaluator → memory
        .add_edge(
            result_router_executor,
            evaluation_executor,
            condition=lambda msg: isinstance(msg, RouterOutput) and msg.comparable,
        )
        .add_edge(evaluation_executor, success_evaluator_executor)
        # success_evaluator → memory: SuccessEvalOutput on parse OK,
        # AbandonSignal on schema-burnout (PRD #17 Slice 2).
        .add_edge(
            success_evaluator_executor,
            memory_summarizer_executor,
            condition=lambda msg: isinstance(msg, SuccessEvalOutput | AbandonSignal),
        )
        # Failure path: no comparable output → failure_evaluator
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
        # Revise / burnout path: failure_evaluator → memory_summarizer
        .add_edge(
            failure_evaluator_executor,
            memory_summarizer_executor,
            condition=lambda msg: isinstance(msg, AbandonSignal | FailureEvalOutput),
        )
        .build()
    )


async def run_iteration(input_msg: IterationInput) -> IterationOutput | None:
    workflow = build_iteration_workflow()
    result: IterationOutput | None = None

    async for event in workflow.run(input_msg, stream=True):
        if hasattr(event, "type") and event.type == "output":
            result = event.data

    return result
