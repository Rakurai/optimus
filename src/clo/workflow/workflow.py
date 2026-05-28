"""CLO optimization iteration workflow — graph builder and runner."""

from __future__ import annotations

from agent_framework import InMemoryCheckpointStorage, Workflow, WorkflowBuilder

from .executors import (
    evaluation_executor,
    experiment_planner_executor,
    failure_analyst_executor,
    memory_summarizer_executor,
    patch_proposer_executor,
    result_router_executor,
    runner_executor,
)
from .messages import IterationInput, IterationOutput


def build_iteration_workflow() -> Workflow:
    return (
        WorkflowBuilder(
            start_executor=failure_analyst_executor,
            checkpoint_storage=InMemoryCheckpointStorage(),
        )
        .add_edge(failure_analyst_executor, experiment_planner_executor)
        .add_edge(experiment_planner_executor, patch_proposer_executor)
        .add_edge(patch_proposer_executor, runner_executor)
        .add_edge(runner_executor, result_router_executor)
        .add_edge(result_router_executor, evaluation_executor)
        .add_edge(evaluation_executor, memory_summarizer_executor)
        .build()
    )


async def run_iteration(input_msg: IterationInput) -> IterationOutput | None:
    workflow = build_iteration_workflow()
    result: IterationOutput | None = None

    async for event in workflow.run(input_msg, stream=True):
        if hasattr(event, "type") and event.type == "output":
            result = event.data

    return result
