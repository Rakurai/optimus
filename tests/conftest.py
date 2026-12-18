from pathlib import Path

import pytest

from tests.git_helpers import add_and_commit, init_repo

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    init_repo(tmp_path)
    (tmp_path / "README.md").write_text("# Test\n")
    add_and_commit("initial commit", cwd=tmp_path)
    return tmp_path


@pytest.fixture
def sample_manifest_data() -> dict:
    return {
        "id": "test-plugin",
        "name": "Test Plugin",
        "runtime": {"type": "cli", "entrypoint": "python plugin/run.py"},
        "surface": [
            {
                "id": "prompt.main",
                "kind": "prompt",
                "path": "plugin/prompts/main.md",
                "description": "Main prompt.",
            },
            {
                "id": "prompts.*",
                "kind": "prompt",
                "path": "plugin/prompts/",
                "directory": True,
                "description": "Any prompt file.",
            },
            {
                "id": "config.runtime",
                "kind": "json_config",
                "path": "plugin/config/runtime.json",
                "description": "Runtime parameters.",
            },
        ],
        "secrets": {"required": ["OPENAI_API_KEY"], "optional": ["LANGSMITH_API_KEY"]},
    }


@pytest.fixture
def sample_policy_data() -> dict:
    return {
        "objective": {"primary_metric": "field_f1", "direction": "maximize"},
        "stop_conditions": {"max_iterations": 20},
    }
