from __future__ import annotations

import pytest

from clo.llm import CostTracker, LLMError, TokenUsage


class TestTokenUsage:
    def test_defaults(self) -> None:
        usage = TokenUsage()
        assert usage.input_tokens == 0
        assert usage.output_tokens == 0
        assert usage.cost_usd == 0.0


class TestCostTracker:
    def test_record_accumulates(self) -> None:
        tracker = CostTracker()
        tracker.record(TokenUsage(input_tokens=100, output_tokens=50, cost_usd=0.01))
        tracker.record(TokenUsage(input_tokens=200, output_tokens=100, cost_usd=0.02))
        assert tracker.total_input_tokens == 300
        assert tracker.total_output_tokens == 150
        assert tracker.total_cost_usd == pytest.approx(0.03)
        assert tracker.total_calls == 2

    def test_empty_tracker(self) -> None:
        tracker = CostTracker()
        assert tracker.total_calls == 0
        assert tracker.total_cost_usd == 0.0


class TestLLMError:
    def test_raises(self) -> None:
        with pytest.raises(LLMError, match="test error"):
            raise LLMError("test error")


class TestGetOpenAIClient:
    def test_missing_endpoint_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("AZURE_AI_PROJECT_ENDPOINT", raising=False)
        from clo.llm import get_openai_client

        with pytest.raises(LLMError, match="AZURE_AI_PROJECT_ENDPOINT"):
            get_openai_client("gpt-4o")
