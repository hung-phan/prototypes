.PHONY: help install fmt lint types test test-cov check demo web clean

help:
	@grep -E '^[a-z-]+:.*?## ' $(MAKEFILE_LIST) | awk -F':.*?## ' '{printf "  %-12s %s\n", $$1, $$2}'

install: ## sync the venv (Python 3.14 via .python-version)
	uv sync

fmt: ## format and auto-fix
	uv run ruff format .
	uv run ruff check --fix .

lint: ## lint without changing anything
	uv run ruff check .
	uv run ruff format --check .

types: ## type check
	uv run ty check

test: ## run the suite in parallel, no AWS calls
	uv run pytest -q

test-cov: ## run with coverage on src/
	uv run pytest -q --cov --cov-report=term-missing

# what CI should run
check: lint types test-cov ## lint + types + tests + the coverage gate

demo: ## end-to-end demo; needs .env and real Bedrock credentials
	uv run python -m dspy_bedrock.demo

web: ## the console at http://127.0.0.1:8000; needs .env and real Bedrock credentials
	uv run --extra litellm python -c "from dspy_bedrock.server import serve; serve()"

clean:
	rm -rf .pytest_cache .ruff_cache .coverage htmlcov
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
