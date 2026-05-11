from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from clo.llm import CostTracker, LLMCallResult, LLMConfig, LLMError, call_llm
from pydantic import BaseModel


class SimpleResponse(BaseModel):
    answer: str
    confidence: float


class TestCostTracker:
    def test_record_accumulates(self) -> None:
        tracker = CostTracker()
        result1 = LLMCallResult[SimpleResponse](
            result=SimpleResponse(answer="a", confidence=0.9),
            input_tokens=100,
            output_tokens=50,
            cost_usd=0.01,
            latency_ms=500.0,
        )
        result2 = LLMCallResult[SimpleResponse](
            result=SimpleResponse(answer="b", confidence=0.8),
            input_tokens=200,
            output_tokens=100,
            cost_usd=0.02,
            latency_ms=600.0,
        )
        tracker.record(result1)
        tracker.record(result2)
        assert tracker.total_input_tokens == 300
        assert tracker.total_output_tokens == 150
        assert tracker.total_cost_usd == pytest.approx(0.03)
        assert tracker.total_calls == 2


class TestCallLLM:
    @patch("clo.llm.litellm")
    def test_successful_call(self, mock_litellm: MagicMock) -> None:
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = '{"answer": "hello", "confidence": 0.95}'
        mock_response.usage.prompt_tokens = 100
        mock_response.usage.completion_tokens = 20
        mock_litellm.completion.return_value = mock_response
        mock_litellm.completion_cost.return_value = 0.005

        config = LLMConfig(model="gpt-4o", temperature=0.2)
        result = call_llm(
            messages=[{"role": "user", "content": "test"}],
            response_model=SimpleResponse,
            config=config,
        )

        assert result.result.answer == "hello"
        assert result.result.confidence == 0.95
        assert result.input_tokens == 100
        assert result.output_tokens == 20
        assert result.cost_usd == 0.005

    @patch("clo.llm.litellm")
    def test_retry_on_parse_failure(self, mock_litellm: MagicMock) -> None:
        bad_response = MagicMock()
        bad_response.choices = [MagicMock()]
        bad_response.choices[0].message.content = '{"invalid": true}'
        bad_response.usage.prompt_tokens = 100
        bad_response.usage.completion_tokens = 10

        good_response = MagicMock()
        good_response.choices = [MagicMock()]
        good_response.choices[0].message.content = '{"answer": "fixed", "confidence": 0.8}'
        good_response.usage.prompt_tokens = 150
        good_response.usage.completion_tokens = 20

        mock_litellm.completion.side_effect = [bad_response, good_response]
        mock_litellm.completion_cost.return_value = 0.003

        config = LLMConfig(model="gpt-4o")
        result = call_llm(
            messages=[{"role": "user", "content": "test"}],
            response_model=SimpleResponse,
            config=config,
        )

        assert result.result.answer == "fixed"
        assert mock_litellm.completion.call_count == 2

    @patch("clo.llm.litellm")
    def test_raises_after_max_retries(self, mock_litellm: MagicMock) -> None:
        mock_litellm.completion.side_effect = RuntimeError("API down")

        config = LLMConfig(model="gpt-4o")
        with pytest.raises(LLMError, match="failed after"):
            call_llm(
                messages=[{"role": "user", "content": "test"}],
                response_model=SimpleResponse,
                config=config,
                max_retries=2,
            )
