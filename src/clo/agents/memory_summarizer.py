from __future__ import annotations

from clo.llm import one_shot_structured_call
from clo.models.agents import FailedDirection, Lesson, MemoryUpdate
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


def mock_summarize_experiment(
    experiment: ExperimentRecord,
    **kwargs: object,
) -> MemoryUpdate:
    lessons: list[Lesson] = []
    failed_directions: list[FailedDirection] = []

    if experiment.passed:
        lessons.append(
            Lesson(
                title=f"Successful: {experiment.hypothesis[:50]}",
                body=experiment.lesson or "This approach worked.",
            )
        )
    else:
        failed_directions.append(
            FailedDirection(
                title=f"Failed: {experiment.hypothesis[:50]}",
                body=experiment.change_description,
                reason="Execution failure",
            )
        )

    return MemoryUpdate(lessons=lessons, failed_directions=failed_directions)


def _build_user_message(experiment: ExperimentRecord) -> str:
    parts = [
        f"Experiment: {experiment.experiment_id}",
        f"Passed: {experiment.passed}",
        f"Hypothesis: {experiment.hypothesis}",
        f"Change: {experiment.change_description}",
        f"Primary metric: {experiment.primary_metric} {experiment.primary_before} → {experiment.primary_after}",
    ]
    if experiment.lesson:
        parts.append(f"Lesson: {experiment.lesson}")
    return "\n".join(parts)
