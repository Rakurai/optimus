"""Message types for the optimizer workflow.

These dataclasses flow between executors as typed messages.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class OptimizeRequest:
    """Input message to kick off one optimizer iteration.

    Carries the path to the system prompt file and configuration.
    """

    prompt_file: str
    data_dir: str = ""
    branch: str = "HEAD"


@dataclass
class BatchEvalResult:
    """Output of running the extraction workflow on all test documents."""

    precision: float = 0.0
    recall: float = 0.0
    f1: float = 0.0
    per_document: list[dict[str, Any]] = field(default_factory=list)
    failures: list[dict[str, Any]] = field(default_factory=list)
    per_field: dict[str, Any] = field(default_factory=dict)
    current_prompt: str = ""
    prompt_file: str = ""
    data_dir: str = ""
    branch: str = "HEAD"


@dataclass
class Diagnosis:
    """Structured analysis of what's going wrong, produced by the reasoning executor."""

    eval_results: BatchEvalResult = field(default_factory=BatchEvalResult)
    diagnosis: str = ""
    failure_patterns: list[dict[str, Any]] = field(default_factory=list)
    root_cause_hypothesis: str = ""
    priority: str = ""
    # Pass-through fields
    current_prompt: str = ""
    prompt_file: str = ""
    data_dir: str = ""
    branch: str = "HEAD"


@dataclass
class OptimizerInput:
    """Full context assembled for the optimizer LLM call."""

    current_prompt: str = ""
    diagnosis: Diagnosis = field(default_factory=Diagnosis)
    history: list[dict[str, Any]] = field(default_factory=list)
    # Pass-through fields
    prompt_file: str = ""
    data_dir: str = ""
    branch: str = "HEAD"
    score_before: float = 0.0


@dataclass
class PromptCandidate:
    """A proposed new system prompt from the optimizer."""

    original_prompt: str = ""
    candidate_prompt: str = ""
    hypothesis: str = ""
    rationale: str = ""
    targeted_failures: list[str] = field(default_factory=list)
    score_before: float = 0.0
    # Pass-through fields
    prompt_file: str = ""
    data_dir: str = ""
    branch: str = "HEAD"
    diagnosis_text: str = ""


@dataclass
class CandidateEvalResult:
    """Result of evaluating the candidate prompt against the baseline."""

    candidate: PromptCandidate = field(default_factory=PromptCandidate)
    score_after: float = 0.0
    subscores: dict[str, float] = field(default_factory=dict)
    accepted: bool = False


@dataclass
class OptimizeResult:
    """Final output of one optimizer iteration."""

    accepted: bool = False
    score_before: float = 0.0
    score_after: float = 0.0
    score_delta: float = 0.0
    hypothesis: str = ""
    rationale: str = ""
    targeted_failures: list[str] = field(default_factory=list)
