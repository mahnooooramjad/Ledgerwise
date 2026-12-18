"""Narrative reports and checked rule suggestions produced by the LLM investigator.

An LLM writes two kinds of text for Ledgerwise: the auditor-facing narrative
of an investigation, and, optionally, a LedgerPolicy rule it suggests. The
narrative is stored as immutable values. A suggested rule is never trusted:
``check_rule_text`` runs it through our own ANTLR parser and semantic
validator, so the language decides whether the LLM's draft means anything.
A suggestion is only ever a draft for a person to review; nothing here adds
a rule to a running policy.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from ledgerwise.dsl.parser import parse_policy
from ledgerwise.dsl.validator import validate


class Confidence(Enum):
    """How sure the investigator is of its narrative.

    Requires: nothing; members are fixed.
    Effects: none; members are immutable singletons.
    Returns: not applicable (an enumeration).
    Raises: ValueError when looked up by an unknown value.
    """

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


def _require_str(value: object, name: str, *, allow_empty: bool = False) -> None:
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a str")
    if not allow_empty and not value.strip():
        raise ValueError(f"{name} must not be empty")


def _require_tuple_of(value: object, kind: type | tuple[type, ...], name: str) -> None:
    if not isinstance(value, tuple) or not all(isinstance(item, kind) for item in value):
        raise TypeError(f"{name} must be a tuple of {getattr(kind, '__name__', kind)}")


@dataclass(frozen=True, slots=True)
class CauseExplanation:
    """One root cause and the investigator's explanation of it.

    Requires: metric and explanation are non-empty strs.
    Effects: none; immutable value.
    Returns: a new CauseExplanation.
    Raises: TypeError if a field is not a str; ValueError if one is empty.
    """

    metric: str
    explanation: str

    def __post_init__(self) -> None:
        _require_str(self.metric, "metric")
        _require_str(self.explanation, "explanation")


@dataclass(frozen=True, slots=True)
class RuleSuggestion:
    """A LedgerPolicy draft and our parser and validator's verdict on it.

    Requires: request and text are strs; issues and rule_names are tuples of
        strs; attempts >= 1; ``valid`` is True exactly when there are no
        issues and at least one rule.
    Effects: none; immutable value.
    Returns: a new RuleSuggestion.
    Raises: TypeError for a wrongly typed field; ValueError if ``valid``
        disagrees with ``issues``/``rule_names`` or attempts < 1.
    """

    request: str
    text: str
    valid: bool
    issues: tuple[str, ...]
    rule_names: tuple[str, ...]
    attempts: int = 1

    def __post_init__(self) -> None:
        _require_str(self.request, "request", allow_empty=True)
        _require_str(self.text, "text", allow_empty=True)
        if not isinstance(self.valid, bool):
            raise TypeError("valid must be a bool")
        _require_tuple_of(self.issues, str, "issues")
        _require_tuple_of(self.rule_names, str, "rule_names")
        if isinstance(self.attempts, bool) or not isinstance(self.attempts, int) or self.attempts < 1:
            raise ValueError("attempts must be a whole number >= 1")
        if self.valid != (not self.issues and bool(self.rule_names)):
            raise ValueError("valid must be True exactly when there are no issues and at least one rule")


@dataclass(frozen=True, slots=True)
class Narrative:
    """The auditor-facing write-up of one investigation.

    ``generated_by`` names the model that wrote it, or ``"planner"`` when the
    offline PlannerModel had to take over; ``fallback_reason`` then says why.

    Requires: summary and generated_by are non-empty strs; causes is a tuple
        of CauseExplanation; recommended_actions is a tuple of non-empty strs;
        confidence is a Confidence; suggested_rule is None or a
        RuleSuggestion; fallback_reason is None or a non-empty str.
    Effects: none; immutable value.
    Returns: a new Narrative.
    Raises: TypeError for a wrongly typed field; ValueError for an empty
        required str.
    """

    summary: str
    causes: tuple[CauseExplanation, ...]
    recommended_actions: tuple[str, ...]
    confidence: Confidence
    suggested_rule: RuleSuggestion | None
    generated_by: str
    fallback_reason: str | None = None

    def __post_init__(self) -> None:
        _require_str(self.summary, "summary")
        _require_tuple_of(self.causes, CauseExplanation, "causes")
        _require_tuple_of(self.recommended_actions, str, "recommended_actions")
        if any(not action.strip() for action in self.recommended_actions):
            raise ValueError("recommended actions must not be empty")
        if not isinstance(self.confidence, Confidence):
            raise TypeError("confidence must be a Confidence")
        if self.suggested_rule is not None and not isinstance(self.suggested_rule, RuleSuggestion):
            raise TypeError("suggested_rule must be None or a RuleSuggestion")
        _require_str(self.generated_by, "generated_by")
        if self.fallback_reason is not None:
            _require_str(self.fallback_reason, "fallback_reason")


def check_rule_text(text: str, request: str = "", attempts: int = 1) -> RuleSuggestion:
    """Judges LedgerPolicy text with our own parser and semantic validator.

    Requires: text and request are strs; attempts >= 1.
    Effects: none.
    Returns: a RuleSuggestion whose issues are every syntax error (as
        ``line L:C message``) and every semantic issue, plus ``"no rule
        found"`` when the text holds no rule at all; ``valid`` is True
        exactly when there are no issues.
    Raises: TypeError if text or request is not a str; ValueError if
        attempts < 1.
    """
    _require_str(text, "text", allow_empty=True)
    _require_str(request, "request", allow_empty=True)
    parsed = parse_policy(text)
    validated = validate(parsed.policy)
    issues = [str(issue) for issue in parsed.errors] + [str(issue) for issue in validated.issues]
    if not parsed.errors and not parsed.policy.rules:
        issues.append("no rule found: expected RULE <name> ON <stream> WHEN ... THEN ... END")
    names = validated.valid_rule_names if not issues else ()
    return RuleSuggestion(request, text, not issues, tuple(issues), names, attempts)
