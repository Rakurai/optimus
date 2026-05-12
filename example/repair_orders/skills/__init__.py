"""Workflow modifier skills — Agent Framework code-defined skills.

Provides 4 skills to a WorkflowModifier agent:
- workflow-planner: read and understand the current workflow
- executor-writer: create/modify executor files
- manifest-editor: update workflow.yaml nodes and edges
- workflow-validator: validate assembly and run evaluation
"""

from .planner import workflow_planner
from .writer import executor_writer
from .editor import manifest_editor
from .validator import workflow_validator

ALL_SKILLS = [workflow_planner, executor_writer, manifest_editor, workflow_validator]

__all__ = [
    "workflow_planner",
    "executor_writer",
    "manifest_editor",
    "workflow_validator",
    "ALL_SKILLS",
]
