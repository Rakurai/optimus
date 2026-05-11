from __future__ import annotations

import time
from typing import Generic, TypeVar

from pydantic import BaseModel, Field

import litellm

T = TypeVar("T", bound=BaseModel)


class LLMConfig(BaseModel):
    provider: str = "openai"
    model: str = "gpt-4o"
    temperature: float = 0.2
    log_llm_content: bool = False


class LLMCallResult(BaseModel, Generic[T]):
    result: T
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: float = 0.0


class CostTracker:
    def __init__(self) -> None:
        self.total_input_tokens: int = 0
        self.total_output_tokens: int = 0
        self.total_cost_usd: float = 0.0
        self.total_calls: int = 0

    def record(self, call_result: LLMCallResult) -> None:  # type: ignore[type-arg]
        self.total_input_tokens += call_result.input_tokens
        self.total_output_tokens += call_result.output_tokens
        self.total_cost_usd += call_result.cost_usd
        self.total_calls += 1


class LLMError(Exception):
    pass


def call_llm(
    messages: list[dict[str, str]],
    response_model: type[T],
    config: LLMConfig,
    max_retries: int = 3,
) -> LLMCallResult[T]:
    last_error: Exception | None = None

    for attempt in range(max_retries):
        start = time.time()
        try:
            response = litellm.completion(
                model=config.model,
                messages=messages,
                temperature=config.temperature,
                response_format={"type": "json_object"},
            )
        except Exception as e:
            last_error = e
            if attempt < max_retries - 1:
                time.sleep(2**attempt)
                continue
            raise LLMError(f"LLM call failed after {max_retries} retries: {e}") from e

        latency_ms = (time.time() - start) * 1000

        content = response.choices[0].message.content or ""
        input_tokens = response.usage.prompt_tokens if response.usage else 0
        output_tokens = response.usage.completion_tokens if response.usage else 0

        cost = litellm.completion_cost(completion_response=response)

        try:
            parsed = response_model.model_validate_json(content)
        except Exception as e:
            if attempt < max_retries - 1:
                messages = messages + [
                    {"role": "assistant", "content": content},
                    {"role": "user", "content": f"Your response failed validation: {e}. Please fix and respond with valid JSON."},
                ]
                last_error = e
                continue
            raise LLMError(f"Failed to parse LLM response after {max_retries} retries: {e}") from e

        return LLMCallResult[response_model](
            result=parsed,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost,
            latency_ms=latency_ms,
        )

    raise LLMError(f"LLM call failed after {max_retries} retries: {last_error}")
