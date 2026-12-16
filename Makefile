.PHONY: setup lint typecheck test check-fast check-full check

setup:
	uv sync --dev
	git config core.hooksPath .githooks

lint:
	uv run ruff check src/ tests/ examples/

typecheck:
	uv run mypy

test:
	uv run pytest --tb=short -q

check-fast: lint typecheck

check-full: test

check: check-fast check-full
