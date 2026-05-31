"""CLO optimization iteration workflow — graph builder and runner."""

from __future__ import annotations

from agent_framework import InMemoryCheckpointStorage, Workflow, WorkflowBuilder

from clo.messages import (
    AbandonSignal,
    IterationInput,
    IterationOutput,
    RouterOutput,
    ValidatorOutput,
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
    validator_executor,
)


def build_iteration_workflow() -> Workflow:
    return (
        WorkflowBuilder(
            start_executor=experiment_planner_executor,
            checkpoint_storage=InMemoryCheckpointStorage(),
        )
        .add_edge(experiment_planner_executor, patch_proposer_executor)
        .add_edge(patch_proposer_executor, validator_executor)
        # Validator passes → runner; validator blocks → patch_proposer (bounded retry).
        .add_edge(
            validator_executor,
            runner_executor,
            condition=lambda msg: isinstance(msg, ValidatorOutput),
        )
        .add_edge(
            validator_executor,
            patch_proposer_executor,
            condition=lambda msg: hasattr(msg, "experiment_plan"),
        )
        # Proposer-check burnout (emitted by runner_executor when its incoming
        # ValidatorOutput carries burnout=True) routes straight to memory.
        .add_edge(
            runner_executor,
            memory_summarizer_executor,
            condition=lambda msg: isinstance(msg, AbandonSignal),
        )
        .add_edge(
            runner_executor,
            result_router_executor,
            condition=lambda msg: not isinstance(msg, AbandonSignal),
        )
        # Success path: comparable output → evaluation → success_evaluator → memory
        .add_edge(
            result_router_executor,
            evaluation_executor,
            condition=lambda msg: isinstance(msg, RouterOutput) and msg.comparable,
        )
        .add_edge(evaluation_executor, success_evaluator_executor)
        .add_edge(success_evaluator_executor, memory_summarizer_executor)
        # Failure path: no comparable output → failure_evaluator
        .add_edge(
            result_router_executor,
            failure_evaluator_executor,
            condition=lambda msg: isinstance(msg, RouterOutput) and not msg.comparable,
        )
        # Repair loop: failure_evaluator → patch_proposer (when repair_target == "repair")
        .add_edge(
            failure_evaluator_executor,
            patch_proposer_executor,
            condition=lambda msg: hasattr(msg, "experiment_plan"),
        )
        # Revise / burnout path: failure_evaluator → memory_summarizer
        .add_edge(
            failure_evaluator_executor,
            memory_summarizer_executor,
            condition=lambda msg: (
                hasattr(msg, "failure_analysis") or isinstance(msg, AbandonSignal)
            ),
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
