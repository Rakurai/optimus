.PHONY: setup lint typecheck check-fast

setup:
	uv sync --dev
	git config core.hooksPath .githooks

lint:
	uv run ruff check src/ tests/ examples/

typecheck:
	uv run mypy

check-fast: lint typecheck
