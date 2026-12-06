"""Shared fixtures: paths and source text of the policy files."""

from __future__ import annotations

from pathlib import Path

import pytest

POLICY_DIR = Path(__file__).resolve().parent.parent / "policies"


def read_policy(name: str) -> str:
    """Returns the text of policies/<name>.policy."""
    return (POLICY_DIR / f"{name}.policy").read_text(encoding="utf-8")


@pytest.fixture
def analyst_text() -> str:
    return read_policy("analyst")


@pytest.fixture
def audit_text() -> str:
    return read_policy("audit")
