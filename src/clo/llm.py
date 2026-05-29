from __future__ import annotations

import os
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

if TYPE_CHECKING:
    from agent_framework_openai import OpenAIChatCompletionClient


class LLMError(Exception):
    pass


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
