"""Public entry point for the Stage 4A concurrent runtime.

The implementation lives in ``ledgerwise.agents.runtime`` because the approved
Stage 4A test contract imports that module path (and checks the class module).
This module re-exports the same public types so applications and the
forthcoming Stage 4B dashboard can import them from one place.
"""

from __future__ import annotations

from ledgerwise.agents.base_worker import (
    BaseAgentWorker,
    ConflictingRecordError,
    FailureCategory,
    RecordOutcome,
    WorkerFailure,
)
from ledgerwise.agents.runtime import (
    LedgerOwnershipError,
    LedgerwiseRuntime,
    RecordReport,
    RuntimeProcessingError,
)

__all__ = [
    "BaseAgentWorker",
    "ConflictingRecordError",
    "FailureCategory",
    "LedgerOwnershipError",
    "LedgerwiseRuntime",
    "RecordOutcome",
    "RecordReport",
    "RuntimeProcessingError",
    "WorkerFailure",
]
