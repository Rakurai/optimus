"""Explicit ``endpoint`` forwarding through the non-Role agent factories."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from clo.agents.factory import create_agent
from clo.agents.proposer_critic import create_proposer_critic
from clo.llm import Endpoint

_ENDPOINT = Endpoint("http://localhost:1337/v1", "lm-studio")


def test_create_agent_forwards_endpoint() -> None:
    with patch("clo.agents.factory.get_openai_client", return_value=MagicMock()) as factory:
        create_agent("patch_proposer", "local-model", skills=[], endpoint=_ENDPOINT)

    factory.assert_called_once_with("local-model", _ENDPOINT)


def test_create_proposer_critic_forwards_endpoint() -> None:
    with patch("clo.agents.factory.get_openai_client", return_value=MagicMock()) as factory:
        create_proposer_critic("local-model", skills=[], endpoint=_ENDPOINT)

    factory.assert_called_once_with("local-model", _ENDPOINT)


def test_create_agent_defaults_to_environment_endpoint() -> None:
    with patch("clo.agents.factory.get_openai_client", return_value=MagicMock()) as factory:
        create_agent("patch_proposer", "gpt-4o", skills=[])

    factory.assert_called_once_with("gpt-4o", None)


def test_endpoint_repr_hides_api_key() -> None:
    assert "lm-studio" not in repr(_ENDPOINT)
