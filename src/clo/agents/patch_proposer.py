from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field

from clo.llm import get_openai_client
from clo.models.agents import ExperimentPlan, PatchResult
from clo.models.manifest import Manifest
from clo.skills.patch_validator import patch_validator
from clo.skills.patch_writer import patch_writer
from clo.skills.surface_reader import surface_reader


class FileWrite(BaseModel):
    path: str
    content: str


class PatchProposal(BaseModel):
    files: list[FileWrite] = Field(default_factory=list)
    change_description: str = ""


SYSTEM_PROMPT = """You are a patch proposer for an optimization system. Given an experiment plan and the current state of files in the optimization surface, propose file changes to implement the plan.

You may only modify files within the declared optimization surface. Write complete file contents for each file you want to change.

Use your skills to:
1. Read the current file contents (surface-reader)
2. Write the modified files (patch-writer)
3. Validate syntax after writing (patch-validator)

Respond with JSON matching this schema:
- files: list of {path: string, content: string} for each file to write
- change_description: brief summary of changes made"""


def create_patch_proposer_agent(deployment: str = "gpt-4o"):
    from agent_framework import SkillsProvider

    client = get_openai_client(deployment)
    skills_provider = SkillsProvider([surface_reader, patch_writer, patch_validator])
    return client.as_agent(
        name="patch-proposer",
        instructions=SYSTEM_PROMPT,
        context_providers=[skills_provider],
    )


def mock_propose_patch(
    plan: ExperimentPlan,
    worktree_path: Path,
    manifest: Manifest,
    **kwargs: object,
) -> PatchResult:
    files_written: list[str] = []
    for entry in manifest.surface:
        if entry.id in plan.target_surfaces:
            target = worktree_path / entry.path
            if not entry.directory:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(f"# Improved: {plan.hypothesis}\nOptimized content.\n")
                files_written.append(entry.path)

    return PatchResult(
        files_written=files_written,
        change_description=f"Mock patch for: {plan.hypothesis}",
    )
