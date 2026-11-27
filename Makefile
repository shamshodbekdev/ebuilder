PY ?= .venv/bin/python

.PHONY: install lint fmt typecheck test check run

install:            ## create venv-independent editable install with dev tools
	$(PY) -m pip install -e ".[dev]"

lint:
	$(PY) -m ruff check src tests
	$(PY) -m ruff format --check src tests

fmt:
	$(PY) -m ruff check --fix src tests
	$(PY) -m ruff format src tests

typecheck:
	$(PY) -m mypy

test:
	$(PY) -m pytest --cov --cov-report=term-missing

check: lint typecheck test   ## the Definition-of-Done gate (CLAUDE.md §9)

run:
	$(PY) -m uvicorn --factory ebuilder.entrypoints.api:build_app --reload --port 8000
