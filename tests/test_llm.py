from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic import BaseModel, ValidationError

from clo.llm import (
    LLMError,
    StructuredOutputError,
    TransientCallError,
    classified_run,
)


class TestLLMError:
    def test_raises(self) -> None:
        with pytest.raises(LLMError, match="test error"):
            raise LLMError("test error")


class TestGetOpenAIClient:
    def test_missing_endpoint_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("AZURE_AI_PROJECT_ENDPOINT", raising=False)
        monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
        from clo.llm import get_openai_client

        with pytest.raises(LLMError, match="AZURE_AI_PROJECT_ENDPOINT"):
            get_openai_client("gpt-4o")

    def test_openai_compatible_endpoint_used_without_azure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("AZURE_AI_PROJECT_ENDPOINT", raising=False)
        monkeypatch.setenv("OPENAI_BASE_URL", "http://localhost:4001/v1")
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
        client_cls = MagicMock()
        monkeypatch.setattr("agent_framework_openai.OpenAIChatCompletionClient", client_cls)
        from clo.llm import get_openai_client

        client = get_openai_client("local-model")

        assert client is client_cls.return_value
        client_cls.assert_called_once_with(
            model="local-model", base_url="http://localhost:4001/v1", api_key="sk-test"
        )

    def test_explicit_endpoint_overrides_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("AZURE_AI_PROJECT_ENDPOINT", "https://example.azure.test")
        monkeypatch.setenv("OPENAI_BASE_URL", "http://localhost:4001/v1")
        monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
        client_cls = MagicMock()
        monkeypatch.setattr("agent_framework_openai.OpenAIChatCompletionClient", client_cls)
        from clo.llm import Endpoint, get_openai_client

        client = get_openai_client("local-model", Endpoint("http://localhost:1337/v1", "lm-studio"))

        assert client is client_cls.return_value
        client_cls.assert_called_once_with(
            model="local-model", base_url="http://localhost:1337/v1", api_key="lm-studio"
        )

    def test_azure_endpoint_wins_over_openai_base_url(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("AZURE_AI_PROJECT_ENDPOINT", "https://example.azure.test")
        monkeypatch.setenv("OPENAI_BASE_URL", "http://localhost:4001/v1")
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
        client_cls = MagicMock()
        monkeypatch.setattr("agent_framework_openai.OpenAIChatCompletionClient", client_cls)
        monkeypatch.setattr("azure.identity.DefaultAzureCredential", MagicMock())
        from clo.llm import get_openai_client

        get_openai_client("gpt-4o")

        kwargs = client_cls.call_args.kwargs
        assert kwargs["azure_endpoint"] == "https://example.azure.test"
        assert "base_url" not in kwargs

    def test_base_url_without_api_key_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("AZURE_AI_PROJECT_ENDPOINT", raising=False)
        monkeypatch.setenv("OPENAI_BASE_URL", "http://localhost:4001/v1")
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        from clo.llm import get_openai_client

        with pytest.raises(LLMError, match="OPENAI_API_KEY"):
            get_openai_client("local-model")


class _FakeSchema(BaseModel):
    """Trivial schema used by classified_run tests."""

    field: str


def _make_response(
    value: Any | None = None, *, raise_on_value: Exception | None = None, text: str = ""
) -> MagicMock:
    """Build a response object whose `.value` returns `value` or raises."""
    response = MagicMock()
    response.text = text
    if raise_on_value is not None:
        type(response).value = property(  # type: ignore[assignment]
            lambda _self, _exc=raise_on_value: (_ for _ in ()).throw(_exc)
        )
    else:
        response.value = value
    return response


def _make_agent(side_effect: Any) -> MagicMock:
    agent = MagicMock()
    agent.run = AsyncMock(side_effect=side_effect)
    return agent


class TestClassifiedRun:
    def test_success_no_retry(self) -> None:
        parsed = _FakeSchema(field="ok")
        response = _make_response(value=parsed)
        agent = _make_agent([response])
        sleep = AsyncMock()

        raw, value = asyncio.run(
            classified_run(
                agent,
                "go",
                response_format=_FakeSchema,
                transient_retry_cap=3,
                sleep=sleep,
            )
        )

        assert raw is response
        assert value == parsed
        sleep.assert_not_called()
        assert agent.run.await_count == 1

    def test_transient_succeeds_within_budget(self) -> None:
        from agent_framework.exceptions import ChatClientException

        parsed = _FakeSchema(field="ok")
        response = _make_response(value=parsed)
        agent = _make_agent(
            [
                ChatClientException("flake-1"),
                ChatClientException("flake-2"),
                response,
            ]
        )
        sleep = AsyncMock()

        _, value = asyncio.run(
            classified_run(
                agent,
                "go",
                response_format=_FakeSchema,
                transient_retry_cap=3,
                sleep=sleep,
            )
        )

        assert value == parsed
        # Two retries → two backoff sleeps.
        assert sleep.await_count == 2
        # Backoff progression: 0.5, 1.0.
        assert sleep.await_args_list[0].args == (0.5,)
        assert sleep.await_args_list[1].args == (1.0,)

    def test_transient_exhausts_budget(self) -> None:
        from agent_framework.exceptions import ChatClientException

        agent = _make_agent(ChatClientException("persistent flake"))
        sleep = AsyncMock()

        with pytest.raises(TransientCallError, match="after 2 retries"):
            asyncio.run(
                classified_run(
                    agent,
                    "go",
                    response_format=_FakeSchema,
                    transient_retry_cap=2,
                    sleep=sleep,
                )
            )
        # Budget=2 → 3 attempts total → 2 sleeps before the final raise.
        assert sleep.await_count == 2
        assert agent.run.await_count == 3

    def test_validation_error_raises_structured(self) -> None:
        # Build a real ValidationError by feeding bad input to _FakeSchema.
        try:
            _FakeSchema.model_validate_json("{}")
            raise AssertionError("expected ValidationError")
        except ValidationError as exc:
            ve = exc

        response = _make_response(raise_on_value=ve, text='{"bad": "payload"}')
        agent = _make_agent([response])

        with pytest.raises(StructuredOutputError) as exc_info:
            asyncio.run(
                classified_run(
                    agent,
                    "go",
                    response_format=_FakeSchema,
                    transient_retry_cap=3,
                    sleep=AsyncMock(),
                )
            )
        err = exc_info.value
        assert err.last_raw_output == '{"bad": "payload"}'
        assert "field" in err.validation_error  # pydantic mentions the missing field

    def test_empty_response_raises_structured_output_error(self) -> None:
        # Slice 2 unifies the legacy "response.value is None" empty-text path
        # with the schema-error path so role executors only need one retry seam.
        response = _make_response(value=None, text="")
        agent = _make_agent([response])

        with pytest.raises(StructuredOutputError, match="empty content"):
            asyncio.run(
                classified_run(
                    agent,
                    "go",
                    response_format=_FakeSchema,
                    transient_retry_cap=3,
                    sleep=AsyncMock(),
                )
            )

    def test_agent_invalid_response_classified_transient(self) -> None:
        from agent_framework.exceptions import AgentInvalidResponseException

        agent = _make_agent(AgentInvalidResponseException("no body"))

        with pytest.raises(TransientCallError):
            asyncio.run(
                classified_run(
                    agent,
                    "go",
                    response_format=_FakeSchema,
                    transient_retry_cap=0,
                    sleep=AsyncMock(),
                )
            )

    def test_asyncio_timeout_classified_transient(self) -> None:
        agent = _make_agent(asyncio.TimeoutError("wrap"))

        with pytest.raises(TransientCallError):
            asyncio.run(
                classified_run(
                    agent,
                    "go",
                    response_format=_FakeSchema,
                    transient_retry_cap=0,
                    sleep=AsyncMock(),
                )
            )

    def test_content_filter_halts_without_retry(self) -> None:
        # Use the framework-level base class — the OpenAI subclass requires a
        # real BadRequestError to construct, but our wrapper catches anything
        # that inherits ChatClientContentFilterException.
        from agent_framework.exceptions import ChatClientContentFilterException

        agent = _make_agent(ChatClientContentFilterException("blocked"))
        sleep = AsyncMock()

        with pytest.raises(TransientCallError, match="content_filter"):
            asyncio.run(
                classified_run(
                    agent,
                    "go",
                    response_format=_FakeSchema,
                    transient_retry_cap=5,
                    sleep=sleep,
                )
            )
        # No retry — content filter is terminal for the prompt.
        sleep.assert_not_called()
        assert agent.run.await_count == 1

    def test_invalid_request_bubbles(self) -> None:
        from agent_framework.exceptions import ChatClientInvalidRequestException

        agent = _make_agent(ChatClientInvalidRequestException("Messages required"))

        with pytest.raises(ChatClientInvalidRequestException):
            asyncio.run(
                classified_run(
                    agent,
                    "go",
                    response_format=_FakeSchema,
                    transient_retry_cap=3,
                    sleep=AsyncMock(),
                )
            )


class TestPublicExports:
    def test_typed_exceptions_importable(self) -> None:
        # Adapter-side LLM clients must be able to import these names.
        from clo.llm import StructuredOutputError as SOE
        from clo.llm import TransientCallError as TCE

        assert issubclass(TCE, LLMError)
        assert issubclass(SOE, LLMError)
