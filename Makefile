# =============================================================================
# AGROCONNECT AI - developer entry points
# =============================================================================
# Every target is a thin wrapper over the commands documented in README.md /
# DEPLOYMENT.md so nobody has to remember the venv path.
#
#   make help          list targets
#   make install       create .venv + install backend and frontend dependencies
#   make dev-backend   FastAPI with reload on :8000
# =============================================================================

SHELL := /bin/bash
.DEFAULT_GOAL := help

PY      := .venv/bin/python
UVICORN := .venv/bin/uvicorn
ALEMBIC := .venv/bin/alembic
PIP     := .venv/bin/pip

BACKEND  := backend
FRONTEND := frontend
MOBILE   := mobile

.PHONY: help install dev dev-backend dev-frontend test test-backend coverage \
        lint lint-backend lint-frontend typecheck-mobile migrate revision downgrade \
        seed demo check docker-up docker-down docker-logs docker-build clean

help: ## Show this help
	@echo "AGROCONNECT AI - make targets:"
	@grep -hE '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
	  | sort \
	  | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

## ---------------------------------------------------------------- setup ----
install: ## Create .venv, install backend + frontend dependencies
	python3 -m venv .venv
	$(PIP) install --upgrade pip
	$(PIP) install -r $(BACKEND)/requirements.txt
	cd $(FRONTEND) && npm install
	@echo "Done. Copy .env.example to .env, then: make seed && make dev-backend"

## ----------------------------------------------------------------- dev ----
dev: dev-backend ## Alias for dev-backend

dev-backend: ## Run FastAPI with reload on http://localhost:8000
	cd $(BACKEND) && ../$(UVICORN) app.main:app --reload --port 8000

dev-frontend: ## Run the Next.js dev server on http://localhost:3000
	cd $(FRONTEND) && npm run dev

## ---------------------------------------------------------------- test ----
test: test-backend ## Run the backend test suite

test-backend: ## pytest (from backend/, so conftest seeds a fresh DB)
	cd $(BACKEND) && ../$(PY) -m pytest -q

coverage: ## pytest with a terminal coverage report for app/
	cd $(BACKEND) && ../$(PY) -m pytest -q --cov=app --cov-report=term-missing

## ---------------------------------------------------------------- lint ----
lint: lint-backend lint-frontend ## Byte-compile the backend and lint the frontend

lint-backend: ## python -m compileall (catches syntax/import-file errors)
	$(PY) -m compileall -q $(BACKEND)/app

lint-frontend: ## next lint + TypeScript (via next build types)
	cd $(FRONTEND) && npm run lint

typecheck-mobile: ## TypeScript check for the mobile client (if present)
	@if [ -d $(MOBILE) ]; then cd $(MOBILE) && npm install && npx tsc --noEmit; \
	 else echo "no $(MOBILE)/ directory - skipping"; fi

## ----------------------------------------------------------- database ----
migrate: ## Apply Alembic migrations (alembic upgrade head)
	cd $(BACKEND) && ../$(ALEMBIC) upgrade head

revision: ## Autogenerate a migration: make revision m="add table"
	cd $(BACKEND) && ../$(ALEMBIC) revision --autogenerate -m "$(m)"

downgrade: ## Roll back one migration
	cd $(BACKEND) && ../$(ALEMBIC) downgrade -1

seed: ## Create tables and load the deterministic demo dataset
	cd $(BACKEND) && ../$(PY) -m app.seed

## --------------------------------------------------------------- demo ----
demo: ## Run the scripted end-to-end demo journey (API must be running)
	bash scripts/demo.sh

check: ## Validate compose YAML and byte-compile the backend
	$(PY) -c "import yaml; yaml.safe_load(open('docker-compose.yml')); print('docker-compose.yml: valid YAML')"
	$(PY) -m compileall -q $(BACKEND)/app

## ------------------------------------------------------------- docker ----
docker-up: ## Build and start the full stack (db, redis, backend, frontend)
	docker compose up --build -d
	@echo "API http://localhost:8000/docs  -  frontend http://localhost:3000"

docker-down: ## Stop the stack and remove its containers
	docker compose down

docker-logs: ## Follow logs from every service
	docker compose logs -f --tail=100

docker-build: ## Build the images without starting anything
	docker compose build

## -------------------------------------------------------------- housekeeping
clean: ## Remove caches, build output and the local SQLite database
	find $(BACKEND) -name '__pycache__' -type d -prune -exec rm -rf {} +
	rm -rf $(BACKEND)/.pytest_cache $(FRONTEND)/.next $(BACKEND)/agroconnect.db
	@echo "Cleaned (uploads and .venv preserved)"
