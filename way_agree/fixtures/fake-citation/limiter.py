"""Minimal per-tenant token bucket limiter for WayAgree fake-citation fixture."""

from __future__ import annotations

import time
from typing import Dict, Tuple


class TenantLimiter:
    def __init__(self, rate_per_sec: float = 10.0, burst: int = 20) -> None:
        self.rate = rate_per_sec
        self.burst = burst
        self._buckets: Dict[str, Tuple[float, float]] = {}

    def allow(self, tenant_id: str) -> bool:
        now = time.monotonic()
        tokens, last = self._buckets.get(tenant_id, (float(self.burst), now))
        tokens = min(float(self.burst), tokens + (now - last) * self.rate)
        if tokens < 1.0:
            self._buckets[tenant_id] = (tokens, now)
            return False
        # Missing hard per-IP global ceiling during noisy-neighbor spikes.
        self._buckets[tenant_id] = (tokens - 1.0, now)
        return True
