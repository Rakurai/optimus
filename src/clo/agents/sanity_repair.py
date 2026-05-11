from __future__ import annotations

from pathlib import Path

from clo.llm import LLMCallResult, LLMConfig, call_llm
from clo.models.agents import SanityRepairResult
from clo.models.evaluation import ValidationError
from clo.models.manifest import Manifest
from clo.models.policy import Policy

from pydantic import BaseModel, Field


class RepairAction(BaseModel):
    path: str
    content: str


class RepairProposal(BaseModel):
    actions: list[RepairAction] = Field(default_factory=list)
    repair_description: str = ""
    confident: bool = True


SYSTEM_PROMPT = """You are a sanity repair agent. A patch was proposed but failed validation. Fix the issues without changing the intent of the original patch.

You may only modify files within the declared optimization surface.

Respond with JSON matching this schema:
- actions: list of {path: string, content: string} for each file to fix
- repair_description: what you fixed
- confident: boolean — false if you cannot fix the issues"""


def repair_validation(
    errors: list[ValidationError],
    worktree_path: Path,
    manifest: Manifest,
    policy: Policy,
    llm_config: LLMConfig,
) -> LLMCallResult[SanityRepairResult]:
    error_desc = "\n".join(f"- [{e.category}] {e.path}: {e.message}" for e in errors)

    surface_contents: list[str] = []
    for entry in manifest.surface:
        file_path = worktree_path / entry.path
        if file_path.is_file():
            try:
                content = file_path.read_text()
                surface_contents.append(f"### {entry.path}\n```\n{content}\n```")
            except Exception:
                pass

    user_content = f"""## Validation Errors
{error_desc}

## Current Files (after failed patch)
{chr(10).join(surface_contents) or 'No readable surface files.'}"""

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]

    result = call_llm(messages, RepairProposal, llm_config)

    files_modified: list[str] = []
    for action in result.result.actions:
        target = worktree_path / action.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(action.content)
        files_modified.append(action.path)

    repair_result = SanityRepairResult(
        files_modified=files_modified,
        repair_description=result.result.repair_description,
        confident=result.result.confident,
    )

    return LLMCallResult[SanityRepairResult](
        result=repair_result,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        cost_usd=result.cost_usd,
        latency_ms=result.latency_ms,
    )


def mock_repair_validation(
    errors: list[ValidationError],
    worktree_path: Path,
    **kwargs: object,
) -> LLMCallResult[SanityRepairResult]:
    result = SanityRepairResult(
        files_modified=[],
        repair_description="Mock repair — no changes made",
        confident=False,
    )
    return LLMCallResult[SanityRepairResult](result=result)
