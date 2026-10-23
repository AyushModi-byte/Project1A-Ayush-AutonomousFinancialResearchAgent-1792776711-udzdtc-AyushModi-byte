# ARA-1 developer targets. Run inside an activated virtualenv (see README "Setup").
# GATE = `make check` = lint + type + import contracts + offline tests with coverage.

PYTHON ?= python

.PHONY: install check lint type imports test test-fast live ledger schemas

install:
	$(PYTHON) -m pip install --upgrade pip
	$(PYTHON) -m pip install -e ".[dev]"

lint:
	$(PYTHON) -m ruff check .
	$(PYTHON) -m ruff format --check .

type:
	$(PYTHON) -m mypy

imports:
	lint-imports

test:
	$(PYTHON) -m pytest -q --cov --cov-report=term-missing

# The offline suite without the full-run end-to-end tests and the stress suite, on every core: under 5 minutes
# (NFR-006). `make test` is the whole suite.
test-fast:
	$(PYTHON) -m pytest -q -n 4 -m "not slow and not live" --ignore=tests/stress

check: lint type imports test

# Error Audit artefacts: ledger completeness, ERROR_LOG field coverage, guard coverage.
# The same assertions run inside `make check` via tests/unit/test_error_audit_guards.py; this
# target is the standalone report (P03 acceptance criterion: unresolved count = 0).
ledger:
	$(PYTHON) scripts/check_ledger.py

# Regenerate the JSON Schemas and the generated data dictionary from the models.
# `make check` verifies they are current via tests/unit/test_schema_export.py.
schemas:
	$(PYTHON) scripts/export_schemas.py

# Live tests hit real APIs (consumes free-tier quota). Requires keys in .env.
# pytest exit code 5 = "no tests collected" (no live tests exist yet) is not a failure.
live:
	ARA_LIVE=1 $(PYTHON) -m pytest -q -m live || [ $$? -eq 5 ]
