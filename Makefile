.PHONY: lint test check

lint:
	uv run ruff check src/ tests/ examples/

test:
	uv run pytest --tb=short -q

check: lint test
