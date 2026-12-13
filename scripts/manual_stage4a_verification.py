"""Manual end-to-end verification of the hardened Stage 4A runtime.

Run from the repository root with the project venv active:

    python scripts/manual_stage4a_verification.py

This script uses the real components:
    StreamSimulator, LedgerwiseRuntime, AnalystAgentWorker, AuditAgentWorker,
    WindowStore, LedgerState, ActionExecutor, InvestigatorAgent and
    OfflineBackend.

No core component is mocked.  The only injected fault is a subclass of the
real OfflineBackend whose ``query_sql`` deliberately raises RuntimeError; that
is the controlled action-execution failure used to verify RuntimeProcessingError
and the published diagnostics.

The script exits with status 1 if any check fails.
"""

from __future__ import annotations

import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ledgerwise.agents.action_executor import ActionExecutor  # noqa: E402
from ledgerwise.agents.investigator_agent import InvestigatorAgent, OfflineBackend  # noqa: E402
from ledgerwise.domain.ledger_state import LedgerState  # noqa: E402
from ledgerwise.domain.records import ActionStatus, Role, TelemetryRecord  # noqa: E402
from ledgerwise.runtime import (  # noqa: E402
    FailureCategory,
    LedgerwiseRuntime,
    RuntimeProcessingError,
)
from ledgerwise.streaming.simulator import StreamSimulator  # noqa: E402

START = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)


class FailingBackend(OfflineBackend):
    """The real offline backend, with one deliberately failing SQL tool."""

    def query_sql(self, sql: str):
        raise RuntimeError("controlled investigator backend failure")


class Verification:
    """Collects named checks so the script reports evidence, not just a pass."""

    def __init__(self) -> None:
        self.passed = 0
        self.failed = 0
        self.skipped = 0

    def check(self, name: str, condition: bool, detail: str = "") -> None:
        if condition:
            self.passed += 1
            print(f"PASS  {name}" + (f"  [{detail}]" if detail else ""))
        else:
            self.failed += 1
            print(f"FAIL  {name}" + (f"  [{detail}]" if detail else ""))

    def note(self, message: str) -> None:
        self.skipped += 1
        print(f"NOT VERIFIED  {message}")

    def summary(self) -> int:
        print()
        print(f"Checks: {self.passed} passed, {self.failed} failed, {self.skipped} not verified")
        return 0 if self.failed == 0 else 1


def verify_successful_runtime(v: Verification) -> None:
    """Real two-worker runtime, real telemetry, duplicate delivery and shutdown."""
    print("=" * 78)
    print("A. Real runtime / both workers / duplicate ingestion / snapshot / shutdown")
    print("=" * 78)

    simulator = StreamSimulator(START)
    records = simulator.scenario("large_txn")
    runtime = LedgerwiseRuntime(simulator)

    v.check(
        "runtime creates both real role workers",
        tuple(worker.role for worker in runtime.workers) == (Role.ANALYST, Role.AUDIT),
        f"roles={tuple(worker.role.value for worker in runtime.workers)}",
    )
    v.check(
        "workers share the runtime WindowStore, LedgerState and ActionExecutor",
        all(
            worker.window_store is runtime.window_store
            and worker.ledger is runtime.ledger
            and worker.executor is runtime.executor
            for worker in runtime.workers
        ),
    )

    runtime.start()
    reports = []
    try:
        for record in records:
            reports.append(runtime.submit(record))

        # Duplicate delivery after the successful batch: the same real record
        # is submitted again.  It must already be present in WindowStore and
        # must not append another event.
        before_records = len(runtime.window_store)
        before_events = len(runtime.ledger)
        duplicate = records[-1]
        duplicate_report = runtime.submit(duplicate)
    finally:
        runtime.stop()
    v.check("graceful shutdown join returns True", runtime.join(timeout=10) is True)
    v.check(
        "all submitted records acknowledged",
        runtime.processed == len(records) + 1,
        f"processed={runtime.processed}, submitted={len(records) + 1}",
    )
    v.check(
        "one real rule fired and all its actions resolved",
        len(runtime.ledger.events()) == 1
        and runtime.ledger.pending_actions(runtime.ledger.events()[0].event_id) == ()
        and len(runtime.ledger.results_for(runtime.ledger.events()[0].event_id))
        == len(runtime.ledger.events()[0].actions),
        f"events={len(runtime.ledger.events())}",
    )
    v.check("successful run records no failures", runtime.failed == 0 and runtime.failures == ())
    v.check("all successful run reports are successful", all(report.successful for report in reports))

    v.check(
        "duplicate record did not change WindowStore size",
        len(runtime.window_store) == before_records == 4,
        f"before={before_records}, after={len(runtime.window_store)}",
    )
    v.check(
        "duplicate record did not append a second event",
        len(runtime.ledger) == before_events == 1,
        f"before={before_events}, after={len(runtime.ledger)}",
    )
    v.check(
        "duplicate report is successful and has no diagnostic",
        duplicate_report.successful and duplicate_report.failures == (),
    )

    snapshot = runtime.snapshot()
    v.check(
        "snapshot exposes the hardened keys",
        {"processed", "succeeded", "failed", "events", "records", "failures"}
        <= set(snapshot),
        f"keys={sorted(snapshot)}",
    )
    v.check(
        "snapshot counters partition and match runtime observers",
        snapshot["processed"] == runtime.processed == len(records) + 1
        and snapshot["succeeded"] == runtime.succeeded == len(records) + 1
        and snapshot["failed"] == runtime.failed == 0,
        f"processed={snapshot['processed']}, succeeded={snapshot['succeeded']}",
    )
    v.check(
        "snapshot failure collection is empty and matches runtime.failures",
        snapshot["failures"] == runtime.failures == () and isinstance(snapshot["failures"], tuple),
    )
    v.check(
        "snapshot records/events are detached tuples",
        isinstance(snapshot["records"], tuple)
        and isinstance(snapshot["events"], tuple)
        and len(snapshot["records"]) == len(records),
    )
    try:
        snapshot["processed"] = -1  # type: ignore[index]
        immutable = False
    except TypeError:
        immutable = True
    v.check("snapshot cannot be mutated", immutable)

    try:
        runtime.submit(records[0])
        rejected = False
    except RuntimeError:
        rejected = True
    v.check("submit after stop is rejected", rejected)

    runtime.window_store._check_rep()
    runtime.ledger._check_rep()
    runtime.executor._check_rep()
    runtime._check_rep()
    v.check("all representation invariants pass after shutdown", True)

    # This script deliberately does not model a live Stage 4B dashboard reading
    # snapshots concurrently with worker activity.
    v.note("snapshot atomicity while workers are actively processing")


def verify_controlled_action_failure(v: Verification) -> None:
    """Real runtime, real workers, real investigator; one controlled backend fault."""
    print()
    print("=" * 78)
    print("B. Controlled action failure / RuntimeProcessingError / diagnostics")
    print("=" * 78)

    simulator = StreamSimulator(START)
    records = simulator.scenario("revenue_drop")
    ledger = LedgerState()

    with tempfile.TemporaryDirectory(prefix="ledgerwise-manual-") as temp:
        backend = FailingBackend(out_dir=Path(temp) / "charts")
        investigator = InvestigatorAgent(backend=backend)
        executor = ActionExecutor(ledger, investigator=investigator)
        runtime = LedgerwiseRuntime(simulator, ledger=ledger, executor=executor)

        caught: RuntimeProcessingError | None = None
        try:
            runtime.run(records)
        except RuntimeProcessingError as exc:
            caught = exc

        v.check("runtime.run raised RuntimeProcessingError", caught is not None)
        if caught is None:
            return

        v.check(
            "runtime shut down despite the failed action",
            runtime.join(timeout=0) is True and runtime.processed == len(records),
            f"processed={runtime.processed}, submitted={len(records)}",
        )
        v.check(
            "failed batch is not reported as successful",
            runtime.failed == 1 and runtime.succeeded == len(records) - 1,
            f"succeeded={runtime.succeeded}, failed={runtime.failed}",
        )
        v.check(
            "exception carries the same diagnostics as runtime.failures",
            caught.failures == runtime.failures and len(runtime.failures) == 1,
            f"failures={len(runtime.failures)}",
        )

        (failure,) = runtime.failures
        v.check(
            "diagnostic identifies an analyst action failure on the final record",
            failure.category is FailureCategory.ACTION
            and failure.worker is Role.ANALYST
            and failure.record_id == records[-1].record_id
            and failure.event_id is not None
            and failure.action is not None
            and failure.action.verb.value == "DRILLDOWN",
            f"record={failure.record_id}, action={failure.action}",
        )
        v.check(
            "diagnostic contains the controlled error",
            failure.error_type == "RuntimeError"
            and "controlled investigator backend failure" in failure.message,
            f"{failure.error_type}: {failure.message}",
        )

        (event,) = ledger.events()
        v.check(
            "failed event has no unresolved actions",
            ledger.pending_actions(event.event_id) == (),
            f"pending={ledger.pending_actions(event.event_id)}",
        )
        results = ledger.results_for(event.event_id)
        v.check(
            "executed action stayed EXECUTED and the interrupted action became FAILED",
            [result.status for result in results]
            == [ActionStatus.EXECUTED, ActionStatus.FAILED],
            f"statuses={[result.status.value for result in results]}",
        )

        snapshot = runtime.snapshot()
        v.check(
            "snapshot exposes the failed record and immutable diagnostics",
            snapshot["failed"] == 1
            and snapshot["failures"] == runtime.failures
            and isinstance(snapshot["failures"], tuple),
            f"snapshot failed={snapshot['failed']}",
        )
        try:
            snapshot["failures"].append(failure)  # type: ignore[union-attr]
            immutable = False
        except AttributeError:
            immutable = True
        v.check("snapshot failure tuple cannot be mutated", immutable)

        runtime.window_store._check_rep()
        runtime.ledger._check_rep()
        runtime.executor._check_rep()
        runtime._check_rep()
        v.check("all representation invariants pass after an action failure", True)


def main() -> int:
    v = Verification()
    print("Ledgerwise Stage 4A manual verification")
    print(f"Repository: {ROOT}")
    print(f"Runtime class: {LedgerwiseRuntime.__module__}.{LedgerwiseRuntime.__name__}")
    print()
    verify_successful_runtime(v)
    verify_controlled_action_failure(v)
    return v.summary()


if __name__ == "__main__":
    raise SystemExit(main())
