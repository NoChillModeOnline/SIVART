.DEFAULT_GOAL := help
SHELL := /bin/bash

# The default uv python dir on this machine is root-owned; keep managed Pythons in a user dir.
export UV_PYTHON_INSTALL_DIR ?= $(HOME)/.local/share/uv-python
UV := uv

.PHONY: help setup lint format typecheck test evals audit secrets migrate backup restore-check calendar-purge services-up services-down logs doctor

help: ## Show available targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

setup: ## Install Python 3.12 + deps, create .env if missing, install git hooks (idempotent)
	$(UV) python install 3.12
	$(UV) sync
	$(UV) run python scripts/gen_dev_secrets.py
	@if [ -d .git ]; then $(UV) run pre-commit install; fi

lint: ## Ruff lint + format check (no changes)
	$(UV) run ruff check .
	$(UV) run ruff format --check .

format: ## Apply ruff fixes and formatting
	$(UV) run ruff check --fix .
	$(UV) run ruff format .

typecheck: ## Pyright (strict)
	$(UV) run pyright

test: ## Pytest with coverage (fails under 80%)
	$(UV) run pytest --cov --cov-report=term-missing

evals: ## Live-model evals against local Ollama (needs it running; uses OLLAMA_MODEL, default qwen3.8:27b)
	RUN_LIVE_EVALS=1 $(UV) run pytest tests/evals/test_live_proposer.py --no-cov -s

audit: ## Dependency review: known vulnerabilities in locked dependencies (pip-audit)
	$(UV) export --frozen --no-emit-project --quiet -o .pip-audit-requirements.txt
	$(UV) run pip-audit --requirement .pip-audit-requirements.txt --no-deps --disable-pip; \
		status=$$?; rm -f .pip-audit-requirements.txt; exit $$status

secrets: ## Scan tracked files for secrets against .secrets.baseline
	git ls-files -z --cached --others --exclude-standard | xargs -0 $(UV) run detect-secrets-hook --baseline .secrets.baseline

backup: ## Dump the database to a user-profile folder outside the repo (needs services-up)
	$(UV) run python -m scripts.db_backup

restore-check: ## Restore the newest dump into a scratch database, compare with the live one, drop it
	$(UV) run python -m scripts.db_restore_check

calendar-purge: ## Erase disconnected calendar accounts (dry run; PURGE_ARGS=--apply deletes)
	$(UV) run python -m scripts.calendar_purge $(PURGE_ARGS)

migrate: ## Apply migrations, then set the app role's password from .env (needs services-up)
	$(UV) run alembic upgrade head
	$(UV) run python -m scripts.provision_db_role

services-up: ## Start postgres and wait until healthy
	docker compose up -d --wait postgres

services-down: ## Stop services (named volumes, i.e. data, are kept)
	docker compose down

logs: ## Follow service logs
	docker compose logs -f --tail=100

doctor: ## Check local environment health
	@printf '%-10s' uv; uv --version
	@printf '%-10s' python; $(UV) run python --version
	@printf '%-10s' node; node --version
	@printf '%-10s' docker; docker version --format '{{.Server.Version}}' 2>/dev/null || echo "NOT RUNNING"
	@printf '%-10s' .env; if [ -f .env ]; then echo present; else echo "missing (run make setup)"; fi
	@printf '%-10s' services; docker compose ps --format '{{.Service}}={{.Status}}' 2>/dev/null | tr '\n' ' '; echo
	@printf '%-10s' disk; df -h . | awk 'NR==2{print $$4" free"}'
