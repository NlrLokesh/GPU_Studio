"""In-memory fault injection registry for Phase 1 chaos and failover testing."""

from __future__ import annotations

from app.core.contracts import ChaosInjectRequest


class ChaosRegistry:
    """Tracks temporary fault injection directives keyed by provider_id."""

    def __init__(self) -> None:
        self._faults: dict[str, ChaosInjectRequest] = {}

    def inject(self, req: ChaosInjectRequest) -> ChaosInjectRequest:
        self._faults[req.provider_id] = req.model_copy(deep=True)
        return self._faults[req.provider_id]

    def clear(self, provider_id: str) -> bool:
        return self._faults.pop(provider_id, None) is not None

    def list_faults(self) -> list[ChaosInjectRequest]:
        return [f.model_copy(deep=True) for f in self._faults.values()]

    def pop_fault(self, provider_id: str) -> ChaosInjectRequest | None:
        fault = self._faults.get(provider_id)
        if fault is None:
            return None
        snapshot = fault.model_copy(deep=True)
        if fault.remaining_hits <= 1:
            self._faults.pop(provider_id, None)
        else:
            self._faults[provider_id] = fault.model_copy(
                update={"remaining_hits": fault.remaining_hits - 1}
            )
        return snapshot
