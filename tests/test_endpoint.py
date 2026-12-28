"""The endpoint seam: the CLI environment."""

from __future__ import annotations

from pathlib import Path

from clo.core.endpoint import choose_endpoint
from clo.models.policy import OptimizerConfig

KEY = "test-credential"

INHERITED_HAZARDS = (
    "CLAUDECODE",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_MODEL",
    "ANTHROPIC_DEFAULT_OPUS_MODEL",
    "ANTHROPIC_SMALL_FAST_MODEL",
    "ANTHROPIC_CUSTOM_HEADERS",
    "ANTHROPIC_BEDROCK_BASE_URL",
    "AWS_PROFILE",
    "AWS_BEARER_TOKEN_BEDROCK",
)


def test_the_environment_overrides_the_inherited_hazards(tmp_path: Path) -> None:
    """The SDK merges the endpoint's variables over the caller's environment, so the effective
    environment of the CLI is the merge; each hazard must be neutral (empty or absent) in it."""
    inherited = dict.fromkeys(INHERITED_HAZARDS, "inherited-value")
    endpoint = choose_endpoint(
        OptimizerConfig(endpoint_name="gw"),
        {"ANTHROPIC_API_KEY": KEY, "ANTHROPIC_BASE_URL": "http://localhost:1337"},
    )

    effective = {**inherited, **endpoint.environment(tmp_path)}

    assert effective["ANTHROPIC_BASE_URL"] == "http://localhost:1337"
    assert effective["ANTHROPIC_API_KEY"] == KEY
    assert effective["CLAUDE_CONFIG_DIR"] == str(tmp_path)
    assert effective["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] == "1"
    assert {name: effective.get(name, "") for name in INHERITED_HAZARDS} == dict.fromkeys(
        INHERITED_HAZARDS, ""
    )
