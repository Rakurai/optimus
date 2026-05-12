from __future__ import annotations

import os
from dataclasses import dataclass
from typing import TYPE_CHECKING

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
    """Single LLM call that parses the response into a Pydantic model.

    Used by memory_summarizer — no skills, no iteration.
    """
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
