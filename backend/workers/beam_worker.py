"""Beam Cloud container-compatible parity worker (permanently quarantined PAID_GATED_DISABLED)."""

from __future__ import annotations

from workers.common.envelope import WorkerJobEnvelope, WorkerResultEnvelope
from workers.modal_worker import execute_envelope as _shared_execute_envelope

QUARANTINED_PAID_GATED_DISABLED = True


def execute_envelope(envelope: WorkerJobEnvelope) -> WorkerResultEnvelope:
    """Execute a verified WorkerJobEnvelope with full parity to modal_worker."""
    return _shared_execute_envelope(envelope)
