"""Optimizer sub-workflow — graph builder and runner.

Builds a graph workflow for one optimization iteration:
    batch_eval → eval_reasoning → load_history → propose_prompt → evaluate_candidate →
        (if accepted) → promote_prompt
        (if rejected) → reject_prompt

This is designed to be called from a larger optimization loop that runs
multiple iterations until a stopping condition is met.
"""

from __future__ import annotations

import asyncio
import os
from typing import Any

from agent_framework import InMemoryCheckpointStorage, WorkflowBuilder

from .executors import (
    batch_eval,
    eval_reasoning,
    evaluate_candidate,
    load_history,
    promote_prompt,
    propose_prompt,
    reject_prompt,
)
from .messages import CandidateEvalResult, OptimizeRequest, OptimizeResult

# ---------------------------------------------------------------------------
# Condition functions for edge routing
# ---------------------------------------------------------------------------


def _is_accepted(message: Any) -> bool:
    """Route to promote_prompt when candidate is accepted."""
    return isinstance(message, CandidateEvalResult) and message.accepted


def _is_rejected(message: Any) -> bool:
    """Route to reject_prompt when candidate is rejected."""
    return isinstance(message, CandidateEvalResult) and not message.accepted


# ---------------------------------------------------------------------------
# Build the optimizer workflow graph
# ---------------------------------------------------------------------------


def build_optimizer_workflow():
    """Construct the optimizer sub-workflow graph.

    Graph:
        batch_eval → eval_reasoning → load_history → propose_prompt → evaluate_candidate
        evaluate_candidate → promote_prompt (condition: accepted)
        evaluate_candidate → reject_prompt (condition: rejected)
    """
    workflow = (
        WorkflowBuilder(
            start_executor=batch_eval,
            checkpoint_storage=InMemoryCheckpointStorage(),
        )
        .add_edge(batch_eval, eval_reasoning)
        .add_edge(eval_reasoning, load_history)
        .add_edge(load_history, propose_prompt)
        .add_edge(propose_prompt, evaluate_candidate)
        .add_edge(evaluate_candidate, promote_prompt, condition=_is_accepted)
        .add_edge(evaluate_candidate, reject_prompt, condition=_is_rejected)
        .build()
    )
    return workflow


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


async def run_optimizer_iteration(
    prompt_file: str | None = None,
    data_dir: str | None = None,
    branch: str = "HEAD",
) -> OptimizeResult | None:
    """Run one optimizer iteration through the workflow graph.

    Args:
        prompt_file: Path to the system prompt file.
        data_dir: Directory containing PDF/JSON test pairs.
        branch: Git branch for history and commits.

    Returns:
        OptimizeResult with accepted/rejected status and metrics.
    """
    workflow = build_optimizer_workflow()

    _data_dir = data_dir or os.path.join(os.path.dirname(__file__), "..", "..", "..", "data", "repair-orders")
    _prompt_file = prompt_file or os.path.join(_data_dir, "system_prompt.txt")

    input_msg = OptimizeRequest(
        prompt_file=os.path.abspath(_prompt_file),
        data_dir=os.path.abspath(_data_dir),
        branch=branch,
    )

    result: OptimizeResult | None = None
    async for event in workflow.run(input_msg, stream=True):
        if hasattr(event, "type") and event.type == "output":
            result = event.data

    return result


async def run_optimizer_loop(
    iterations: int = 1,
    prompt_file: str | None = None,
    data_dir: str | None = None,
    branch: str = "HEAD",
) -> list[OptimizeResult]:
    """Run multiple optimizer iterations, stopping on rejection.

    Args:
        iterations: Maximum number of iterations.
        prompt_file: Path to the system prompt file.
        data_dir: Directory containing PDF/JSON test pairs.
        branch: Git branch for history and commits.

    Returns:
        List of OptimizeResult for each iteration run.
    """
    results = []

    for i in range(iterations):
        print(f"\n{'=' * 60}")
        print(f"[optimizer] Iteration {i + 1}/{iterations}")
        print(f"{'=' * 60}")

        result = await run_optimizer_iteration(prompt_file, data_dir, branch)

        if result:
            results.append(result)
            if not result.accepted:
                print(f"[optimizer] Iteration {i + 1} rejected. Stopping.")
                break
            print(f"[optimizer] Iteration {i + 1} accepted! (delta: {result.score_delta:+.4f})")
        else:
            print(f"[optimizer] Iteration {i + 1} produced no result. Stopping.")
            break

    return results


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------


def main() -> None:
    """CLI entry point for running the optimizer."""
    import argparse

    parser = argparse.ArgumentParser(description="Run the prompt optimizer workflow")
    parser.add_argument("--iterations", type=int, default=1, help="Number of optimization iterations")
    parser.add_argument("--prompt-file", default=None, help="Path to system prompt file")
    parser.add_argument("--data-dir", default=None, help="Directory with PDF/JSON test pairs")
    parser.add_argument("--branch", default="HEAD", help="Git branch for history")
    args = parser.parse_args()

    results = asyncio.run(
        run_optimizer_loop(
            iterations=args.iterations,
            prompt_file=args.prompt_file,
            data_dir=args.data_dir,
            branch=args.branch,
        )
    )

    print(f"\n{'=' * 60}")
    print(f"[optimizer] Complete: {len(results)} iteration(s)")
    for i, r in enumerate(results):
        status = "✓" if r.accepted else "✗"
        print(
            f"  {status} Iteration {i + 1}: {r.score_before:.4f} → {r.score_after:.4f} "
            f"({r.score_delta:+.4f}) — {r.hypothesis}"
        )


if __name__ == "__main__":
    main()
