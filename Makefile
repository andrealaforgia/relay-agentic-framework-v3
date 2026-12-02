.DEFAULT_GOAL := check
.PHONY: services test test-shard typecheck lint check

services:  ## Start the PostgreSQL and Redis the integration tests need
	docker compose up -d --wait

test: services  ## Unit and integration tests; no model calls
	uv run --all-extras pytest

# One part of the tests, for a pipeline that runs the parts side by side: every test
# file is in exactly one of SHARDS parts, dealt out in turn from the sorted list. All
# the parts together are `make test`.
SHARDS ?= 1
SHARD ?= 0
test-shard: services
	uv run --all-extras pytest $$(find tests -name 'test_*.py' | LC_ALL=C sort | awk 'NR % $(SHARDS) == $(SHARD)')

typecheck:
	uv run --all-extras mypy

lint:
	uv run ruff check
	uv run ruff format --check

check: lint typecheck test  ## Everything that must pass before a commit
