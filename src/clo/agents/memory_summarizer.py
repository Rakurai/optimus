from __future__ import annotations

from clo.llm import one_shot_structured_call
from clo.models.agents import MemoryUpdate
from clo.models.experiment import ExperimentRecord


SYSTEM_PROMPT = """You are a memory summarizer for an optimization system. After each experiment, extract lessons learned and failed directions to help future experiments avoid repetition.

Respond with JSON matching this schema:
- lessons: list of {title: string, body: string} — insights that help future experiments
- failed_directions: list of {title: string, body: string, reason: string} — approaches that should not be retried"""


def summarize_experiment_with_llm(
    experiment: ExperimentRecord,
    deployment: str = "gpt-4o",
) -> MemoryUpdate:
    from clo.llm import get_openai_client

    client = get_openai_client(deployment)
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": _build_user_message(experiment)},
    ]
    result, _usage = one_shot_structured_call(client, messages, MemoryUpdate)
    return result


def _build_user_message(experiment: ExperimentRecord) -> str:
    parts = [
        f"Experiment: {experiment.experiment_id}",
        f"Passed: {experiment.passed}",
        f"Hypothesis: {experiment.hypothesis}",
        f"Change: {experiment.change_description}",
        f"Primary metric: {experiment.primary_metric} "
        f"{experiment.primary_before} → {experiment.primary_after}",
    ]
    if experiment.lesson:
        parts.append(f"Lesson: {experiment.lesson}")
    return "\n".join(parts)
