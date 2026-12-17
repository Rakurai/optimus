"""The endpoint seam: the two refusals, the base URL order and the CLI environment."""

from __future__ import annotations

from pathlib import Path

import pytest

from clo.core.endpoint import EndpointError, choose_endpoint
from clo.models.policy import OptimizerConfig

KEY = "test-credential"


def test_hosted_configuration_is_refused() -> None:
    with pytest.raises(EndpointError) as caught:
        choose_endpoint("experimenter", OptimizerConfig(hosted=True), {"ANTHROPIC_API_KEY": KEY})

    assert caught.value.code == "ENDPOINT_UNSUPPORTED"


@pytest.mark.parametrize("environ", [{}, {"MY_KEY": ""}])
def test_an_unset_or_empty_credential_variable_is_refused_by_name(environ: dict[str, str]) -> None:
    with pytest.raises(EndpointError) as caught:
        choose_endpoint("experimenter", OptimizerConfig(api_key_env="MY_KEY"), environ)

    assert caught.value.code == "ENDPOINT_UNCONFIGURED"
    assert "MY_KEY" in caught.value.message


def test_the_setting_wins_over_the_caller_base_url() -> None:
    environ = {"ANTHROPIC_API_KEY": KEY, "ANTHROPIC_BASE_URL": "http://caller"}

    configured = choose_endpoint("experimenter", OptimizerConfig(base_url="http://setting"), environ)
    inherited = choose_endpoint("experimenter", OptimizerConfig(), environ)
    default = choose_endpoint("experimenter", OptimizerConfig(), {"ANTHROPIC_API_KEY": KEY})

    assert configured.base_url == "http://setting"
    assert inherited.base_url == "http://caller"
    assert default.base_url is None


def test_the_environment_overrides_the_inherited_hazards(tmp_path: Path) -> None:
    endpoint = choose_endpoint(
        "experimenter", OptimizerConfig(endpoint_name="gw"), {"ANTHROPIC_API_KEY": KEY}
    )

    env = endpoint.environment(tmp_path)

    assert endpoint.name == "gw"
    assert env["ANTHROPIC_API_KEY"] == KEY
    assert env["CLAUDE_CONFIG_DIR"] == str(tmp_path)
    assert env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] == "1"
    for name in ("CLAUDECODE", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX",
                 "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_MODEL", "AWS_PROFILE",
                 "ANTHROPIC_DEFAULT_OPUS_MODEL"):
        assert env[name] == ""


def test_the_credential_is_not_in_the_repr() -> None:
    endpoint = choose_endpoint("experimenter", OptimizerConfig(), {"ANTHROPIC_API_KEY": KEY})

    assert KEY not in repr(endpoint)
