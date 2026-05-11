from __future__ import annotations

from clo.llm import LLMCallResult, LLMConfig, call_llm
from clo.models.agents import MemoryUpdate, Lesson, FailedDirection
from clo.models.evaluation import EvaluationResult
from clo.models.experiment import ExperimentDecision, ExperimentRecord


SYSTEM_PROMPT = """You are a memory summarizer for an optimization system. After each experiment, extract lessons learned and failed directions to help future experiments avoid repetition.

Respond with JSON matching this schema:
- lessons: list of {title: string, body: string} — insights that help future experiments
- failed_directions: list of {title: string, body: string, reason: string} — approaches that should not be retried"""


def summarize_experiment(
    experiment: ExperimentRecord,
    evaluation: EvaluationResult,
    baseline: EvaluationResult,
    history: list[ExperimentRecord],
    llm_config: LLMConfig,
) -> LLMCallResult[MemoryUpdate]:
    user_content = f"""## Experiment
ID: {experiment.experiment_id}
Hypothesis: {experiment.hypothesis}
Decision: {experiment.decision.value}
Change: {experiment.change_description}
Lesson from commit: {experiment.lesson}

## Metrics
Before: {experiment.metrics_before}
After: {experiment.metrics_after}

## Evaluation Details
Passed: {evaluation.passed}
Failure modes: {evaluation.failure_modes or []}
Failure summary: {evaluation.failure_summary or 'None'}"""

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]

    return call_llm(messages, MemoryUpdate, llm_config)


def mock_summarize_experiment(
    experiment: ExperimentRecord,
    **kwargs: object,
) -> LLMCallResult[MemoryUpdate]:
    lessons: list[Lesson] = []
    failed_directions: list[FailedDirection] = []

    if experiment.decision == ExperimentDecision.promoted:
        lessons.append(Lesson(
            title=f"Successful: {experiment.hypothesis[:50]}",
            body=experiment.lesson or "This approach worked.",
        ))
    elif experiment.decision == ExperimentDecision.failed:
        failed_directions.append(FailedDirection(
            title=f"Failed: {experiment.hypothesis[:50]}",
            body=experiment.change_description,
            reason="Execution failure",
        ))

    result = MemoryUpdate(lessons=lessons, failed_directions=failed_directions)
    return LLMCallResult[MemoryUpdate](result=result)
