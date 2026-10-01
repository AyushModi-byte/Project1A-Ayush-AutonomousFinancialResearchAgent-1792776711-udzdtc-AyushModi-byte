# ARA-1 developer targets. Run inside an activated virtualenv (see README "Setup").
# GATE = `make check` = lint + type + import contracts + offline tests with coverage.

PYTHON ?= python

.PHONY: install check lint type imports test live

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

check: lint type imports test

# Live tests hit real APIs (consumes free-tier quota). Requires keys in .env.
# pytest exit code 5 = "no tests collected" (no live tests exist yet) is not a failure.
live:
	ARA_LIVE=1 $(PYTHON) -m pytest -q -m live || [ $$? -eq 5 ]
