.PHONY: lint typecheck test check

lint:
	uv run ruff check src/ tests/ examples/

typecheck:
	uv run mypy

test:
	uv run pytest --tb=short -q

check: lint typecheck test
