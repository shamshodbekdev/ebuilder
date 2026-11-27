PY ?= .venv/bin/python

.PHONY: install lint fmt typecheck test test-integration check run

install:            ## editable install with dev tools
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

# Runs against a disposable PostgreSQL container on a random free local port.
# The container is started with auto-removal and stopped on exit, even if tests fail.
test-integration:
	@cid=$$(docker run -d --rm -e POSTGRES_USER=ebuilder -e POSTGRES_PASSWORD=test \
		-e POSTGRES_DB=ebuilder -p 127.0.0.1::5432 postgres:16-alpine); \
	trap "docker stop $$cid >/dev/null" EXIT; \
	until docker exec $$cid pg_isready -U ebuilder -q 2>/dev/null; do sleep 0.5; done; sleep 1; \
	port=$$(docker port $$cid 5432/tcp | head -1 | cut -d: -f2); \
	TEST_DATABASE_URL=postgresql+asyncpg://ebuilder:test@127.0.0.1:$$port/ebuilder \
		$(PY) -m pytest tests/integration -m integration

check: lint typecheck test   ## the Definition-of-Done gate (CLAUDE.md §9)

run:
	$(PY) -m uvicorn --factory ebuilder.entrypoints.api:build_app --reload --port 8000
