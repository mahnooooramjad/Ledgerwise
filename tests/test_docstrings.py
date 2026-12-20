"""Checks that every public function, method, property and class of Ledgerwise
documents its contract as Requires / Effects-or-Returns / Raises.

Testing strategy (partitions):
- object kind: module-level function / class / method / property.
- module: every hand-written module (generated ANTLR code is excluded).
- name: public (checked) / private or dunder (skipped).
"""

from __future__ import annotations

import importlib
import inspect

import pytest

MODULES = [
    "ledgerwise.dashboard.model",
    "ledgerwise.dashboard.service",
    "ledgerwise.dashboard.monitor",
    "ledgerwise.dsl.ast",
    "ledgerwise.dsl.errors",
    "ledgerwise.dsl.parser",
    "ledgerwise.dsl.builder",
    "ledgerwise.dsl.validator",
    "ledgerwise.dsl.evaluator",
    "ledgerwise.dsl.tree",
    "ledgerwise.demo",
    "ledgerwise.domain.records",
    "ledgerwise.domain.ledger_state",
    "ledgerwise.domain.window_store",
    "ledgerwise.routing.escalation_router",
    "ledgerwise.agents.investigator_agent",
    "ledgerwise.agents.narrative",
    "ledgerwise.agents.llm_model",
    "ledgerwise.llm_demo",
    "ledgerwise.agents.action_executor",
    "ledgerwise.agents.base_worker",
    "ledgerwise.agents.analyst_worker",
    "ledgerwise.agents.audit_worker",
    "ledgerwise.agents.runtime",
    "ledgerwise.streaming.simulator",
    "ledgerwise.streaming.source",
]


def public_objects() -> list[tuple[str, object]]:
    found: list[tuple[str, object]] = []
    for module_name in MODULES:
        module = importlib.import_module(module_name)
        for name, obj in vars(module).items():
            if name.startswith("_") or getattr(obj, "__module__", None) != module_name:
                continue
            if inspect.isfunction(obj):
                found.append((f"{module_name}.{name}", obj))
            elif inspect.isclass(obj):
                found.append((f"{module_name}.{name}", obj))
                for member_name, member in vars(obj).items():
                    if member_name.startswith("_"):
                        continue
                    if isinstance(member, property):
                        found.append((f"{module_name}.{name}.{member_name}", member.fget))
                    elif inspect.isfunction(member):
                        found.append((f"{module_name}.{name}.{member_name}", member))
    return found


@pytest.mark.parametrize("qualname,obj", public_objects(), ids=lambda v: v if isinstance(v, str) else "")
def test_public_api_documents_its_contract(qualname: str, obj: object) -> None:
    doc = inspect.getdoc(obj) or ""
    assert "Requires" in doc, f"{qualname}: no Requires section"
    assert "Effects" in doc or "Returns" in doc, f"{qualname}: no Effects/Returns section"
    assert "Raises" in doc, f"{qualname}: no Raises section"


def test_the_check_sees_a_reasonable_number_of_objects() -> None:
    assert len(public_objects()) > 60
