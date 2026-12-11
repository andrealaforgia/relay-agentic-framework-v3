.DEFAULT_GOAL := check
.PHONY: test typecheck lint check

test:  ## The tests; no model is called
	uv run pytest

typecheck:
	uv run mypy

lint:
	uv run ruff check
	uv run ruff format --check

check: lint typecheck test  ## Everything that must pass before a commit
