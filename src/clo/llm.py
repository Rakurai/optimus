from __future__ import annotations

import asyncio
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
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


@dataclass
class TokenUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0


# USD cost per 1K tokens, by deployment / model id.
# Sources: Azure OpenAI public pricing (gpt-4o, gpt-4o-mini, gpt-4-turbo, gpt-4, gpt-35-turbo).
# Unknown deployments fall through to (0, 0) — token counts still accumulate, cost stays zero.
_PRICES_PER_1K: dict[str, tuple[float, float]] = {
    "gpt-4o": (0.0025, 0.01),
    "gpt-4o-mini": (0.00015, 0.0006),
    "gpt-4-turbo": (0.01, 0.03),
    "gpt-4": (0.03, 0.06),
    "gpt-35-turbo": (0.0005, 0.0015),
    "gpt-3.5-turbo": (0.0005, 0.0015),
}


def _price_for(deployment: str) -> tuple[float, float]:
    """Return (input, output) USD price per 1K tokens for ``deployment``.

    Falls through to ``(0.0, 0.0)`` for unknown deployments. The deployment
    string passed by Azure-style configs (e.g. ``"my-gpt4o-prod"``) often
    embeds the base model id; we match on the longest known suffix/substring.
    """
    if deployment in _PRICES_PER_1K:
        return _PRICES_PER_1K[deployment]
    # Best-effort: pick the longest known model id that occurs in the deployment label.
    candidates = [m for m in _PRICES_PER_1K if m in deployment]
    if candidates:
        return _PRICES_PER_1K[max(candidates, key=len)]
    return (0.0, 0.0)


class CostTracker:
    def __init__(self) -> None:
        self.total_input_tokens: int = 0
        self.total_output_tokens: int = 0
        self.total_cost_usd: float = 0.0
        self.total_calls: int = 0

    def record(self, usage: TokenUsage) -> None:
        self.total_input_tokens += usage.input_tokens
        self.total_output_tokens += usage.output_tokens
        self.total_cost_usd += usage.cost_usd
        self.total_calls += 1

    def record_token_usage(
        self, *, deployment: str, input_tokens: int, output_tokens: int
    ) -> TokenUsage:
        """Record token counts and compute cost from the price table.

        Returns the constructed :class:`TokenUsage` so callers can inspect
        the cost attributed to a single call.
        """
        in_price, out_price = _price_for(deployment)
        cost = (input_tokens / 1000.0) * in_price + (output_tokens / 1000.0) * out_price
        usage = TokenUsage(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost,
        )
        self.record(usage)
        return usage

    def record_agent_response(self, *, deployment: str, response: Any) -> TokenUsage | None:  # noqa: ANN401
        """Pull token usage off an ``agent_framework`` response and record it.

        Reads ``response.usage_details`` (a ``UsageDetails`` TypedDict with
        ``input_token_count`` / ``output_token_count``). Returns ``None``
        and records nothing when the field is absent or empty — some
        providers (and the in-memory mocks used in tests by default) do
        not surface usage. This must never raise: the LLM call already
        succeeded; failing to attribute its cost is not a fatal error.
        """
        usage_details = getattr(response, "usage_details", None)
        if not usage_details:
            return None
        try:
            in_tok = int(usage_details.get("input_token_count") or 0)
            out_tok = int(usage_details.get("output_token_count") or 0)
        except (AttributeError, TypeError, ValueError):
            return None
        if in_tok == 0 and out_tok == 0:
            return None
        return self.record_token_usage(
            deployment=deployment, input_tokens=in_tok, output_tokens=out_tok
        )


def get_openai_client(deployment: str) -> OpenAIChatCompletionClient:
    """Create an OpenAIChatCompletionClient via Azure AI Project.

    Requires AZURE_AI_PROJECT_ENDPOINT env var and Azure CLI login
    or managed identity for DefaultAzureCredential.
    """
    from agent_framework_openai import OpenAIChatCompletionClient
    from azure.identity import DefaultAzureCredential

    endpoint = os.environ.get("AZURE_AI_PROJECT_ENDPOINT")
    if not endpoint:
        raise LLMError("AZURE_AI_PROJECT_ENDPOINT environment variable is required")

    credential = DefaultAzureCredential()
    return OpenAIChatCompletionClient(
        model=deployment,
        azure_endpoint=endpoint,
        credential=credential,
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

    Returns ``(raw_response, parsed_value)``. Callers attribute token usage
    from ``raw_response`` and use ``parsed_value`` as the role's structured
    output. The parsed value is always populated on success — an empty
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


def one_shot_structured_call[T: BaseModel](
    client: OpenAIChatCompletionClient,
    messages: list[dict[str, str]],
    response_model: type[T],
    temperature: float = 0.2,
) -> tuple[T, TokenUsage]:
    """Single LLM call that parses the response into a Pydantic model."""
    response = client.chat.completions.create(  # type: ignore[attr-defined]
        model=client._deployment if hasattr(client, "_deployment") else "gpt-4o",
        messages=messages,
        temperature=temperature,
        response_format={"type": "json_object"},
    )

    content = response.choices[0].message.content or "{}"
    input_tokens = response.usage.prompt_tokens if response.usage else 0
    output_tokens = response.usage.completion_tokens if response.usage else 0

    try:
        parsed = response_model.model_validate_json(content)
    except Exception as e:
        raise LLMError(f"Failed to parse LLM response into {response_model.__name__}: {e}") from e

    usage = TokenUsage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )
    return parsed, usage
