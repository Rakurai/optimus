"""The retired agent stack is gone from the declared and locked dependencies."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).parent.parent

RETIRED_DEPENDENCIES = {
    "agent-framework-core",
    "agent-framework-openai",
    "azure-identity",
    "azure-ai-projects",
}
ONLY_PULLED_IN_BY_THEM = {
    "azure-core",
    "azure-storage-blob",
    "msal",
    "msal-extensions",
    "openai",
    "opentelemetry-api",
}
RETIRED_MODULE_PATTERNS = ("agent_framework", "azure", "openai")


def _name(requirement: str) -> str:
    return re.split(r"[<>=!~;\[ ]", requirement, maxsplit=1)[0].lower().replace("_", "-")


def _pyproject() -> dict[str, object]:
    return tomllib.loads((ROOT / "pyproject.toml").read_text())


def test_the_declared_dependencies_name_none_of_the_retired_stack() -> None:
    project = _pyproject()["project"]
    assert isinstance(project, dict)
    declared = {_name(r) for r in project["dependencies"]}
    assert declared & RETIRED_DEPENDENCIES == set()


def test_the_agent_sdk_stays_pinned() -> None:
    project = _pyproject()["project"]
    assert isinstance(project, dict)
    assert "claude-agent-sdk==0.1.48" in project["dependencies"]


def test_the_lock_holds_nothing_the_retired_stack_pulled_in() -> None:
    locked = set(re.findall(r'^name = "([^"]+)"$', (ROOT / "uv.lock").read_text(), re.MULTILINE))
    assert locked & (RETIRED_DEPENDENCIES | ONLY_PULLED_IN_BY_THEM) == set()


def test_mypy_carries_no_override_for_the_retired_stack() -> None:
    tool = _pyproject()["tool"]
    assert isinstance(tool, dict)
    modules = [m for o in tool["mypy"]["overrides"] for m in o["module"]]
    stale = [m for m in modules if m.split(".")[0].startswith(RETIRED_MODULE_PATTERNS)]
    assert stale == []
