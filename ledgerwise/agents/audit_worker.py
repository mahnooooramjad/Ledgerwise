"""The audit role worker: control and fraud rules from audit.policy."""

from __future__ import annotations

from ledgerwise.agents.base_worker import BaseAgentWorker
from ledgerwise.domain.records import Role


class AuditAgentWorker(BaseAgentWorker):
    """A BaseAgentWorker that evaluates the AUDIT policy.

    Abstraction Function (AF):
        AF(policy, store, ledger, executor, prefix) = the audit worker that
        applies the audit policy to payments, approvals, returns and sales
        records.

    Representation Invariant (RI):
        The inherited RI of BaseAgentWorker holds, and ``role`` is always
        Role.AUDIT.

    Safety from rep exposure and thread safety are inherited unchanged: the
    collaborators are read-only properties and the shared ADTs provide their
    own locking.

    Requires: as BaseAgentWorker, with a policy for the audit role.
    Effects: creates an audit worker.
    Returns: a new AuditAgentWorker.
    Raises: TypeError as BaseAgentWorker.
    """

    @property
    def role(self) -> Role:
        """Requires: nothing.
        Returns: Role.AUDIT.
        Raises: nothing.
        """
        return Role.AUDIT
