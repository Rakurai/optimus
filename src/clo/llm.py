from __future__ import annotations

import asyncio
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ValidationError

if TYPE_CHECKING:
    from agent_framework import Agent
    from agent_framework_openai import OpenAIChatCompletionClient


class LLMError(Exception):
    """Base class for LLM-boundary errors.

    Surfaces startup-time configuration problems (e.g. missing endpoint env
    var) and the two per-call subclasses below. Per-call sites should raise
    one of the subclasses, not the base.
    """


class TransientCallError(LLMError):
    """Retryable infrastructure-level LLM call failure.

    Network errors, transport timeouts, 5xx responses, rate limits, auth
    errors, and content-filter rejections all map here. ``classified_run``
    bounds retries with backoff; on exhaustion it re-raises this type out
    of the executor and the run loop halts the chain (PRD #17 Slice 1).

    Distinct from ``StructuredOutputError``: a transient is not the model's
    fault, so it must not consume ``max_abandoned_iterations`` slots.
    """


class StructuredOutputError(LLMError):
    """Model returned content that does not satisfy the requested schema.

    Carries the raw output and the validation message so a role-loop can
    re-attempt with the validation error appended as Feedback (PRD #17
    Slice 2). Slice 1 lets it propagate; each role wires its own retry
    seam in Slice 2.
    """

    def __init__(
        self,
        message: str,
        *,
        last_raw_output: str = "",
        validation_error: str = "",
    ) -> None:
        super().__init__(message)
        self.last_raw_output = last_raw_output
        self.validation_error = validation_error

    def to_feedback(self, schema_name: str) -> str:
        """Render this error as Feedback prose for the next agent attempt.

        Every role-retry loop appends the same shape of message — naming
        the schema, surfacing the validator's complaint, and asking the
        model to re-emit. Co-locating the renderer here keeps that wording
        in one place so the four-plus call sites can't drift.
        """
        return (
            f"FEEDBACK: your previous response did not parse as `{schema_name}`. "
            f"The validation error was: {self.validation_error}. "
            "Re-emit the response strictly satisfying the schema."
        )


@dataclass(frozen=True)
class Endpoint:
    """An explicit OpenAI-compatible endpoint for one call."""

    base_url: str
    api_key: str = field(repr=False)


def get_openai_client(
    deployment: str, endpoint: Endpoint | None = None
) -> OpenAIChatCompletionClient:
    """Create an OpenAIChatCompletionClient for ``deployment``.

    Azure AI Project is the default: when AZURE_AI_PROJECT_ENDPOINT is set,
    the client authenticates with DefaultAzureCredential (Azure CLI login or
    managed identity). Otherwise, when OPENAI_BASE_URL is set, the client
    talks to that OpenAI-compatible endpoint (a LiteLLM proxy, Ollama, ...)
    with OPENAI_API_KEY, and ``deployment`` is the model name the endpoint
    serves. The Azure variable wins when both are set, so an existing Azure
    setup never changes behavior because of an unrelated OPENAI_BASE_URL.

    An explicit ``endpoint`` overrides all of the above for this one client,
    so a single process can address several endpoints (e.g. a frontier
    gateway and a local model server).
    """
    from agent_framework_openai import OpenAIChatCompletionClient

    if endpoint is not None:
        return OpenAIChatCompletionClient(
            model=deployment,
            base_url=endpoint.base_url,
            api_key=endpoint.api_key,
        )

    azure_endpoint = os.environ.get("AZURE_AI_PROJECT_ENDPOINT")
    if azure_endpoint:
        from azure.identity import DefaultAzureCredential

        return OpenAIChatCompletionClient(
            model=deployment,
            azure_endpoint=azure_endpoint,
            credential=DefaultAzureCredential(),
        )

    base_url = os.environ.get("OPENAI_BASE_URL")
    if base_url:
        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            raise LLMError("OPENAI_API_KEY environment variable is required with OPENAI_BASE_URL")
        return OpenAIChatCompletionClient(
            model=deployment,
            base_url=base_url,
            api_key=api_key,
        )

    raise LLMError(
        "AZURE_AI_PROJECT_ENDPOINT environment variable is required "
        "(or OPENAI_BASE_URL and OPENAI_API_KEY for an OpenAI-compatible endpoint)"
    )


async def classified_run[T: BaseModel](
    agent: Agent,
    prompt: str,
    *,
    response_format: type[T],
    transient_retry_cap: int,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> tuple[Any, T]:
    """Run an agent and classify failures at the LLM boundary.

    Returns ``(raw_response, parsed_value)``. Callers use ``parsed_value``
    as the role's structured output; ``raw_response`` is exposed for
    runner/adapter-side observability (cost tracking, tracing) and is
    otherwise unused by the framework. The parsed value is always
    populated on success — an empty
    response is reclassified as a ``StructuredOutputError`` so every malformed
    path (empty text, schema mismatch, JSON parse failure) flows through the
    same retry seam (PRD #17 Slice 2).

    Raises:
        TransientCallError: after ``transient_retry_cap`` retries are
            exhausted on a transient infrastructure failure (network,
            5xx, auth, rate-limit, content-filter). Caught at the run-loop
            seam to halt the chain — does not consume an abandoned slot.
        StructuredOutputError: when the response text fails Pydantic
            validation, the response is empty, or non-Pydantic JSON parse
            fails. No internal retry — each primary role's executor decides
            its own retry-with-Feedback policy.

    The transient catch tuple covers ``ChatClientException`` (the
    ``agent_framework_openai`` chat client wraps ``httpx.RequestError``,
    ``APITimeoutError``, ``RateLimitError``, ``InternalServerError``,
    ``AuthenticationError``, etc. into this type), plus higher-level
    agent-side variants and ``asyncio.TimeoutError`` for callers that wrap
    ``agent.run`` with their own timeout. Programmer-error variants
    (``AgentInvalidRequestException``, ``ChatClientInvalidRequestException``)
    are deliberately excluded — they should bubble loudly.

    Content-filter responses surface as ``ChatClientContentFilterException``
    (subclass of ``ChatClientException``). They are caught by the transient
    tuple, but re-raised immediately as a one-shot ``TransientCallError``
    without consuming retry budget — the same prompt will not pass on retry.
    """
    from agent_framework.exceptions import (
        AgentInvalidAuthException,
        AgentInvalidRequestException,
        AgentInvalidResponseException,
        ChatClientContentFilterException,
        ChatClientException,
        ChatClientInvalidRequestException,
    )

    transient_types: tuple[type[BaseException], ...] = (
        ChatClientException,
        AgentInvalidAuthException,
        AgentInvalidResponseException,
        asyncio.TimeoutError,
    )
    # Programmer-error subclasses caught only to be re-raised unchanged —
    # see docstring. Listed explicitly so a future refactor doesn't fold
    # them into the transient bucket by accident.
    programmer_error_types: tuple[type[BaseException], ...] = (
        ChatClientInvalidRequestException,
        AgentInvalidRequestException,
    )

    response: Any = None
    attempt = 0
    while True:
        try:
            response = await agent.run(prompt, options={"response_format": response_format})
            break
        except programmer_error_types:
            raise
        except ChatClientContentFilterException as exc:
            # Content-filter is terminal for this prompt; re-prompt with the
            # same input will fail the same way. Surface as a no-retry halt.
            raise TransientCallError(f"content_filter: {exc}") from exc
        except transient_types as exc:
            attempt += 1
            if attempt > transient_retry_cap:
                raise TransientCallError(
                    f"transient call failure after {transient_retry_cap} retries: {exc}"
                ) from exc
            # Linear exponential backoff capped at 8s. Deterministic in
            # tests via the injected ``sleep`` stub.
            delay = min(0.5 * (2 ** (attempt - 1)), 8.0)
            await sleep(delay)

    try:
        value = response.value
    except ValidationError as exc:
        raise StructuredOutputError(
            f"Model output did not satisfy {response_format.__name__}: {exc}",
            last_raw_output=getattr(response, "text", "") or "",
            validation_error=str(exc),
        ) from exc
    except ValueError as exc:
        # Non-Pydantic structured format that failed JSON parse.
        raise StructuredOutputError(
            f"Model output is not valid JSON: {exc}",
            last_raw_output=getattr(response, "text", "") or "",
            validation_error=str(exc),
        ) from exc

    if value is None:
        # Empty-text responses share the malformed path so a single retry seam
        # in the executor handles every "no usable structured output" case
        # (PRD #17 Slice 2).
        raise StructuredOutputError(
            f"Model returned empty content for {response_format.__name__}",
            last_raw_output=getattr(response, "text", "") or "",
            validation_error="empty response",
        )

    return response, value
