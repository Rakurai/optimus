"""CLO optimization iteration workflow — graph builder and runner."""

from __future__ import annotations

from agent_framework import InMemoryCheckpointStorage, Workflow, WorkflowBuilder

from .executors import (
    evaluator_executor,
    experiment_planner_executor,
    failure_analyst_executor,
    memory_summarizer_executor,
    patch_proposer_executor,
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
        .add_edge(patch_proposer_executor, evaluator_executor)
        .add_edge(evaluator_executor, memory_summarizer_executor)
        .build()
    )


async def run_iteration(input_msg: IterationInput) -> IterationOutput | None:
    workflow = build_iteration_workflow()
    result: IterationOutput | None = None

    async for event in workflow.run(input_msg, stream=True):
        if hasattr(event, "type") and event.type == "output":
            result = event.data

    return result
