"""The analyst role worker: business-performance rules from analyst.policy."""

from __future__ import annotations

from ledgerwise.agents.base_worker import BaseAgentWorker
from ledgerwise.domain.records import Role


class AnalystAgentWorker(BaseAgentWorker):
    """A BaseAgentWorker that evaluates the ANALYST policy.

    Abstraction Function (AF):
        AF(policy, store, ledger, executor, prefix) = the analyst worker that
        applies the analyst policy to sales, inventory, payments and customer
        records.

    Representation Invariant (RI):
        The inherited RI of BaseAgentWorker holds, and ``role`` is always
        Role.ANALYST.

    Safety from rep exposure and thread safety are inherited unchanged: the
    collaborators are read-only properties and the shared ADTs provide their
    own locking.

    Requires: as BaseAgentWorker, with a policy for the analyst role.
    Effects: creates an analyst worker.
    Returns: a new AnalystAgentWorker.
    Raises: TypeError as BaseAgentWorker.
    """

    @property
    def role(self) -> Role:
        """Requires: nothing.
        Returns: Role.ANALYST.
        Raises: nothing.
        """
        return Role.ANALYST
