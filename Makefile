# Shortcuts for working on Optimum. `make help` lists them.
PYTHON ?= python3.11
VENV := backend/.venv/bin

.PHONY: help setup backend frontend test check bench bench-llm fixtures docker

help: ## list the targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  %-10s %s\n", $$1, $$2}'

setup: ## create backend/.venv, install both apps, create backend/.env
	cd backend && $(PYTHON) -m venv .venv && .venv/bin/pip install -e ".[dev]"
	cd frontend && npm ci
	@test -f backend/.env || cp backend/.env.example backend/.env

backend: ## run the API on http://127.0.0.1:8000 (reloads on change)
	cd backend && .venv/bin/uvicorn app.main:app --reload --reload-dir app --port 8000

frontend: ## run the web app on http://127.0.0.1:5173
	cd frontend && npm run dev

test: ## run every test except the ones that call Claude
	cd backend && .venv/bin/pytest
	cd frontend && npm test

check: ## lint, format check and type check both apps
	cd backend && .venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/mypy
	cd frontend && npm run lint && npm run format:check && npm run typecheck

bench: ## solve the benchmark models and compare with their known optima
	cd backend && .venv/bin/optimum-bench run

bench-llm: ## formulate each benchmark prompt with Claude and grade it (spends credits)
	cd backend && .venv/bin/optimum-bench llm

fixtures: ## refresh the frontend's test fixtures from real API responses
	cd backend && .venv/bin/python scripts/export_frontend_fixtures.py

docker: ## build and run both containers on http://localhost:8080
	docker compose up --build
