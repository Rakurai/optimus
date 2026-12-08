"""Tests for :func:`clo.role_runner.typed_call`.

``typed_call`` is the framework's reusable structured-output LLM call
primitive — schema retry plus transient classification, without any
chain-level semantics. Adapters use it for internal LLM calls that need
the same retry/exception patterns as Roles but are not Roles.

Tests mock at the LLM boundary (``clo.role_runner.get_openai_client``)
following ADR-0003.
"""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from pydantic import BaseModel

from clo.llm import StructuredOutputError, TransientCallError
from clo.role_runner import typed_call


class _Schema(BaseModel):
    answer: str


def _agent_with_responses(*responses: Any) -> MagicMock:
    agent = MagicMock()
    idx = {"i": 0}

    async def driver(*_a: Any, **_kw: Any) -> Any:
        i = idx["i"]
        idx["i"] += 1
        return responses[i]

    agent.run = driver
    client = MagicMock()
    client.as_agent.return_value = agent
    return client


def _malformed_response() -> MagicMock:
    response = MagicMock()
    response.value = None
    response.text = ""
    return response


def _ok_response(parsed: Any) -> MagicMock:
    response = MagicMock()
    response.value = parsed
    response.text = ""
    return response


def test_typed_call_returns_parsed_value() -> None:
    canned = _Schema(answer="hello")
    client = _agent_with_responses(_ok_response(canned))

    with patch("clo.role_runner.get_openai_client", return_value=client):
        result = asyncio.run(
            typed_call(
                instructions="be helpful",
                prompt="what?",
                response_format=_Schema,
                deployment="gpt-4o",
                schema_retry_cap=2,
                transient_retry_cap=2,
            )
        )

    assert result == canned
    assert client.as_agent.call_count == 1


def test_typed_call_recovers_after_one_schema_error() -> None:
    """A single malformed response splices Feedback into the next attempt."""
    canned = _Schema(answer="recovered")
    client = _agent_with_responses(_malformed_response(), _ok_response(canned))

    with patch("clo.role_runner.get_openai_client", return_value=client):
        result = asyncio.run(
            typed_call(
                instructions="x",
                prompt="y",
                response_format=_Schema,
                deployment="gpt-4o",
                schema_retry_cap=2,
                transient_retry_cap=2,
            )
        )

    assert result.answer == "recovered"
    assert client.as_agent.call_count == 2


def test_typed_call_raises_structured_output_error_on_burnout() -> None:
    """Schema-retry exhaustion raises StructuredOutputError — adapter decides
    what that means. There is no AbandonSignal, no chain-level mapping."""
    client = _agent_with_responses(
        _malformed_response(),
        _malformed_response(),
        _malformed_response(),
    )

    with patch("clo.role_runner.get_openai_client", return_value=client):
        with pytest.raises(StructuredOutputError):
            asyncio.run(
                typed_call(
                    instructions="x",
                    prompt="y",
                    response_format=_Schema,
                    deployment="gpt-4o",
                    schema_retry_cap=2,
                    transient_retry_cap=2,
                )
            )

    # cap=2 → 3 attempts (initial + 2 retries).
    assert client.as_agent.call_count == 3


def test_typed_call_propagates_transient_burnout() -> None:
    """A TransientCallError raised by ``classified_run`` propagates unchanged
    — schema retry does not mask infrastructure burnout."""

    async def fake_classified_run(*_a: Any, **_kw: Any) -> Any:
        raise TransientCallError("simulated transient burnout")

    client = _agent_with_responses(_ok_response(_Schema(answer="never seen")))

    with (
        patch("clo.role_runner.get_openai_client", return_value=client),
        patch("clo.role_runner.classified_run", side_effect=fake_classified_run),
    ):
        with pytest.raises(TransientCallError, match="simulated transient burnout"):
            asyncio.run(
                typed_call(
                    instructions="x",
                    prompt="y",
                    response_format=_Schema,
                    deployment="gpt-4o",
                    schema_retry_cap=2,
                    transient_retry_cap=2,
                )
            )


def test_typed_call_passes_explicit_endpoint_to_client_factory() -> None:
    from clo.llm import Endpoint

    endpoint = Endpoint("http://localhost:1337/v1", "lm-studio")
    client = _agent_with_responses(_ok_response(_Schema(answer="hi")))

    with patch("clo.role_runner.get_openai_client", return_value=client) as factory:
        asyncio.run(
            typed_call(
                instructions="be helpful",
                prompt="what?",
                response_format=_Schema,
                deployment="local-model",
                schema_retry_cap=0,
                transient_retry_cap=0,
                endpoint=endpoint,
            )
        )

    factory.assert_called_once_with("local-model", endpoint)
