.PHONY: lint test check

lint:
	uv run ruff check src/ tests/ examples/
	uv run ruff format --check src/ tests/ examples/

test:
	uv run pytest --tb=short -q

check: lint test
