.PHONY: init install start stop restart status logs clean test-llm test-dry test-agent \
	fmt fmt-check lint lint-hints typecheck test mutate mutate-changed check check-fast verify

CTL = ./scripts/ctl.sh
UV = uv run --frozen
BASE ?= origin/main
PYTEST_WORKERS ?= auto

init:
	$(UV) python -m scripts.init_env

install:
	uv sync --frozen
	@command -v lark-cli >/dev/null 2>&1 || { echo "lark-cli not found. Run: npx @larksuite/cli@latest install"; exit 1; }
	@echo "Dependencies installed."

start:
	@$(CTL) start

stop:
	@$(CTL) stop

restart:
	@$(CTL) restart

status:
	@$(CTL) status

logs:
	@$(CTL) logs

clean:
	rm -rf run/ .pytest_cache .mypy_cache .ruff_cache .coverage
	find . -name __pycache__ -not -path "./.venv/*" -prune -exec rm -rf {} +

test-llm:
	$(UV) python -m scripts.llm_smoke

test-dry:
	$(UV) python -m scripts.agent_smoke --dry

test-agent:
	$(UV) python -m scripts.agent_smoke

fmt:
	$(UV) ruff format .
	$(UV) ruff check --fix-only --select I .

fmt-check:
	$(UV) ruff format --check .

lint:
	$(UV) ruff check .
	$(UV) lint-imports

lint-hints:
	$(UV) ruff check . --select PLR0913,PLR0915 --exit-zero

typecheck:
	$(UV) mypy .

test:
	$(UV) pytest -n $(PYTEST_WORKERS) --cov --cov-report=term-missing:skip-covered

mutate:
	rm -rf mutants
	$(UV) mutmut run
	$(UV) python -m scripts.mutation_gate

check: fmt-check lint typecheck test

check-fast:
	@test -n "$(FILE)" || { echo "usage: make check-fast FILE=<path>"; exit 2; }
	$(UV) ruff format --check $(FILE)
	$(UV) ruff check $(FILE)
	$(UV) mypy $(FILE)

mutate-changed:
	@set -f; modules="$$(git diff --name-only $(BASE)...HEAD | $(UV) python -m scripts.mutation_gate --pick)"; \
	if [ -z "$$modules" ]; then echo "no mutation-gated module changed, skipping"; exit 0; fi; \
	rm -rf mutants; \
	$(UV) mutmut run $$($(UV) python -m scripts.mutation_gate --patterns $$modules) && \
	$(UV) python -m scripts.mutation_gate $$modules

verify: check mutate
