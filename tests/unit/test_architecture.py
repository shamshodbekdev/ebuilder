"""Enforce the Clean Architecture dependency rule (CLAUDE.md §1) by static import analysis.

The test parses every module with ``ast`` instead of importing it, so a forbidden import fails
the build even if it sits in a branch that never runs.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

PACKAGE_ROOT = Path(__file__).resolve().parents[2] / "src" / "ebuilder"

# Third-party frameworks that must not leak into the inner layers.
FRAMEWORKS = (
    "aiogram",
    "fastapi",
    "starlette",
    "sqlalchemy",
    "redis",
    "pydantic",
    "pydantic_settings",
    "httpx",
    "dishka",
    "arq",
    "telethon",
)

FORBIDDEN: dict[str, tuple[str, ...]] = {
    "domain": (
        "ebuilder.application",
        "ebuilder.infrastructure",
        "ebuilder.presentation",
        "ebuilder.entrypoints",
        "ebuilder.di",
        "ebuilder.config",
        "structlog",  # the domain does not log; application may
        *FRAMEWORKS,
    ),
    "application": (
        "ebuilder.infrastructure",
        "ebuilder.presentation",
        "ebuilder.entrypoints",
        "ebuilder.di",
        *FRAMEWORKS,
    ),
    "infrastructure": ("ebuilder.presentation", "ebuilder.entrypoints"),
    "presentation": ("ebuilder.infrastructure", "ebuilder.entrypoints"),
}


def _imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module)
    return found


def _violations(layer: str) -> list[str]:
    banned = FORBIDDEN[layer]
    problems = []
    for path in sorted((PACKAGE_ROOT / layer).rglob("*.py")):
        for module in _imported_modules(path):
            if any(module == b or module.startswith(f"{b}.") for b in banned):
                problems.append(f"{path.relative_to(PACKAGE_ROOT)} imports {module}")
    return problems


@pytest.mark.parametrize("layer", sorted(FORBIDDEN))
def test_layer_respects_dependency_rule(layer: str) -> None:
    assert (PACKAGE_ROOT / layer).is_dir(), f"layer package missing: {layer}"
    assert _violations(layer) == []


def test_rule_detects_violation(tmp_path: Path) -> None:
    """Guard against the checker silently passing because it parses nothing."""
    bad = tmp_path / "bad.py"
    bad.write_text("from sqlalchemy import select\nimport ebuilder.infrastructure.db\n")
    assert {"sqlalchemy", "ebuilder.infrastructure.db"} <= _imported_modules(bad)
