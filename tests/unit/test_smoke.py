"""Smoke test: every top-level ARA-1 package imports cleanly and is documented."""

import importlib

import pytest

TOP_LEVEL_PACKAGES = [
    "ara",
    "agent",
    "graph",
    "tools",
    "memory",
    "synthesis",
    "verification",
    "evaluation",
    "scripts",
]


@pytest.mark.parametrize("name", TOP_LEVEL_PACKAGES)
def test_package_imports_with_docstring(name: str) -> None:
    module = importlib.import_module(name)
    assert module.__doc__, f"package {name!r} is missing its module docstring"
