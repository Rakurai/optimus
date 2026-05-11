from __future__ import annotations

import json
from pathlib import Path

from clo.llm import LLMCallResult, LLMConfig, call_llm
from clo.models.agents import PatchResult
from clo.models.agents import ExperimentPlan
from clo.models.manifest import Manifest
from clo.models.policy import Policy

from pydantic import BaseModel, Field


class FileWrite(BaseModel):
    path: str
    content: str


class PatchProposal(BaseModel):
    files: list[FileWrite] = Field(default_factory=list)
    change_description: str = ""


SYSTEM_PROMPT = """You are a patch proposer for an optimization system. Given an experiment plan and the current state of files in the optimization surface, propose file changes to implement the plan.

You may only modify files within the declared optimization surface. Write complete file contents for each file you want to change.

Respond with JSON matching this schema:
- files: list of {path: string, content: string} for each file to write
- change_description: brief summary of changes made"""


def propose_patch(
    plan: ExperimentPlan,
    worktree_path: Path,
    manifest: Manifest,
    policy: Policy,
    llm_config: LLMConfig,
) -> LLMCallResult[PatchResult]:
    surface_contents: list[str] = []
    for entry in manifest.surface:
        file_path = worktree_path / entry.path
        if file_path.is_file():
            try:
                content = file_path.read_text()
                surface_contents.append(f"### {entry.path}\n```\n{content}\n```")
            except Exception:
                surface_contents.append(f"### {entry.path}\n(unreadable)")
        elif entry.directory and file_path.is_dir():
            for child in sorted(file_path.rglob("*")):
                if child.is_file():
                    rel = child.relative_to(worktree_path)
                    try:
                        content = child.read_text()
                        surface_contents.append(f"### {rel}\n```\n{content}\n```")
                    except Exception:
                        pass

    user_content = f"""## Experiment Plan
Hypothesis: {plan.hypothesis}
Target surfaces: {plan.target_surfaces}
Strategy: {plan.change_strategy}
Expected impact: {plan.expected_impact}

## Current Surface Files
{chr(10).join(surface_contents) or 'No surface files found.'}

## Surface Declaration
{json.dumps([s.model_dump() for s in manifest.surface], indent=2)}"""

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]

    result = call_llm(messages, PatchProposal, llm_config)

    files_written: list[str] = []
    for file_write in result.result.files:
        target = worktree_path / file_write.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(file_write.content)
        files_written.append(file_write.path)

    patch_result = PatchResult(
        files_written=files_written,
        change_description=result.result.change_description,
    )

    return LLMCallResult[PatchResult](
        result=patch_result,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        cost_usd=result.cost_usd,
        latency_ms=result.latency_ms,
    )


def mock_propose_patch(
    plan: ExperimentPlan,
    worktree_path: Path,
    manifest: Manifest,
    **kwargs: object,
) -> LLMCallResult[PatchResult]:
    files_written: list[str] = []
    for entry in manifest.surface:
        if entry.id in plan.target_surfaces:
            target = worktree_path / entry.path
            if not entry.directory:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(f"# Improved: {plan.hypothesis}\nOptimized content.\n")
                files_written.append(entry.path)

    result = PatchResult(
        files_written=files_written,
        change_description=f"Mock patch for: {plan.hypothesis}",
    )
    return LLMCallResult[PatchResult](result=result)
