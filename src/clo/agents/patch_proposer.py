from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from clo.llm import get_openai_client

if TYPE_CHECKING:
    from agent_framework import Agent, Skill

SYSTEM_PROMPT = """You are a patch proposer for an optimization system. Given an experiment plan and the current state of files in the optimization surface, propose file changes to implement the plan.

You may only modify files within the declared optimization surface. Write complete file contents for each file you want to change.

Use your skills to:
1. Read the current file contents (surface-reader)
2. Write the modified files (patch-writer)
3. Validate syntax after writing (patch-validator)

After writing files, always validate them. If validation fails, fix the issues and re-validate until clean.

Respond with JSON matching this schema:
- files_written: list of file paths that were written
- change_description: brief summary of changes made"""


def create_patch_proposer_agent(deployment: str, skills: Sequence[Skill]) -> Agent:
    from agent_framework import SkillsProvider

    client = get_openai_client(deployment)
    skills_provider = SkillsProvider(skills=list(skills))
    return client.as_agent(
        name="patch-proposer",
        instructions=SYSTEM_PROMPT,
        context_providers=[skills_provider],
    )
