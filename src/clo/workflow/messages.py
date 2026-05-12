"""Message types for the CLO optimization workflow.

These dataclasses flow between executors as typed messages.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from clo.models.agents import ExperimentPlan, FailureAnalysis, MemoryUpdate, PatchResult
from clo.models.evaluation import EvaluationResult
from clo.models.experiment import ExperimentRecord
from clo.models.manifest import Manifest
from clo.models.policy import Policy


@dataclass
class IterationInput:
    repo_path: Path
    worktree_path: Path
    manifest: Manifest
    policy: Policy
    history: list[ExperimentRecord] = field(default_factory=list)
    best_metrics: dict[str, float] = field(default_factory=dict)
    baseline_eval: EvaluationResult = field(
        default_factory=lambda: EvaluationResult(aggregate_metrics={}, passed=True)
    )
    lessons: str = ""
    failed_directions: str = ""
    run_id: str = ""
    experiment_id: str = ""
    baseline_ref: str = ""


@dataclass
class AnalysisResult:
    failure_analysis: FailureAnalysis
    input: IterationInput


@dataclass
class PlanResult:
    experiment_plan: ExperimentPlan
    stop_recommendation: bool = False
    stop_reason: str = ""
    input: IterationInput = field(
        default_factory=lambda: IterationInput(
            repo_path=Path(),
            worktree_path=Path(),
            manifest=Manifest(
                id="",
                name="",
                runtime={"type": "cli", "entrypoint": ""},
                evaluation={"evaluator": ""},
            ),
            policy=Policy(objective={"primary_metric": "", "direction": "maximize"}),
        )
    )


@dataclass
class PatchOutput:
    patch_result: PatchResult | None = None
    validation_failure: list[str] = field(default_factory=list)
    input: IterationInput = field(
        default_factory=lambda: IterationInput(
            repo_path=Path(),
            worktree_path=Path(),
            manifest=Manifest(
                id="",
                name="",
                runtime={"type": "cli", "entrypoint": ""},
                evaluation={"evaluator": ""},
            ),
            policy=Policy(objective={"primary_metric": "", "direction": "maximize"}),
        )
    )


@dataclass
class EvalOutput:
    evaluation_result: EvaluationResult = field(
        default_factory=lambda: EvaluationResult(aggregate_metrics={}, passed=False)
    )
    patch_result: PatchResult | None = None
    input: IterationInput = field(
        default_factory=lambda: IterationInput(
            repo_path=Path(),
            worktree_path=Path(),
            manifest=Manifest(
                id="",
                name="",
                runtime={"type": "cli", "entrypoint": ""},
                evaluation={"evaluator": ""},
            ),
            policy=Policy(objective={"primary_metric": "", "direction": "maximize"}),
        )
    )


@dataclass
class IterationOutput:
    experiment_record: ExperimentRecord | None = None
    memory_update: MemoryUpdate | None = None
    stop_recommendation: bool = False
    stop_reason: str = ""
