from pathlib import Path

import pytest

from clo.core.git_ops import add_and_commit, init_repo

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
        "contracts": {
            "input_schema": "plugin/schemas/input.schema.json",
            "output_schema": "plugin/schemas/output.schema.json",
        },
        "evaluation": {"evaluator": "clo/evaluator.py"},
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
    # 'constraints' is deprecated; kept here to test the deprecation warning path
    return {
        "objective": {"primary_metric": "field_f1", "direction": "maximize"},
        "constraints": {"max_cost_per_case_usd": 0.10, "max_latency_p95_ms": 5000},
        "stop_conditions": {"max_iterations": 20},
        "optimizer": {
            "deployment": "gpt-4o",
            "temperature": 0.2,
            "log_llm_content": False,
        },
        "secrets": {"provider": "env", "redact_in_logs": True},
    }
