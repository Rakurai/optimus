"""Workflow modifier agent.

Wires up all skills into a single agent that can read, plan, modify,
and validate the repair-order extraction workflow.
"""

import os

from agent_framework import SkillsProvider
from azure.ai.projects import AIProjectClient
from azure.identity import DefaultAzureCredential
from openai_chat_completion_client import OpenAIChatCompletionClient

from .editor import manifest_editor
from .planner import workflow_planner
from .validator import workflow_validator
from .writer import executor_writer

SYSTEM_PROMPT = """\
You are a workflow engineer that modifies a graph-based repair order extraction pipeline.

The pipeline processes BMW repair order PDFs through a series of nodes:
PDF → image extraction → OCR → JSON structuring → (optional validation)

You have four skills:
1. **workflow-planner** — Read the current workflow topology and executor source code
2. **executor-writer** — Create or modify executor files
3. **manifest-editor** — Update workflow.yaml (add/remove nodes and edges)
4. **workflow-validator** — Validate assembly and run evaluation

## Standard Workflow for Changes

1. READ: Use workflow-planner to understand current state
2. PLAN: Describe what changes are needed
3. WRITE: Create any new executor files using executor-writer
4. EDIT: Wire new nodes/edges into workflow.yaml using manifest-editor
5. VALIDATE: Run validate to confirm assembly works
6. (OPTIONAL) EVALUATE: Run run_eval to measure accuracy impact

## Rules

- Always validate after making changes
- Never remove the start node without setting a new one
- Keep executor IDs consistent between @executor(id=...) and workflow.yaml
- Message types must be dataclasses with the @dataclass decorator
- Each node receives one message type and outputs one message type
"""


def create_workflow_modifier_agent():
    """Create and return the workflow modifier agent."""
    skills_provider = SkillsProvider(
        skills=[
            workflow_planner,
            executor_writer,
            manifest_editor,
            workflow_validator,
        ]
    )

    endpoint = os.environ.get("AZURE_AI_PROJECT_ENDPOINT")
    deployment = os.environ.get("AZURE_OPENAI_DEPLOYMENT_NAME", "gpt-4o")

    client = OpenAIChatCompletionClient(
        endpoint=endpoint,
        credential=DefaultAzureCredential(),
        deployment=deployment,
    )

    agent = client.as_agent(
        name="workflow-modifier",
        instructions=SYSTEM_PROMPT,
        context_providers=[skills_provider],
    )

    return agent
