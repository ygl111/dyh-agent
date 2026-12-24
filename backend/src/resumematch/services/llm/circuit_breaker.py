"""Sliding consecutive-failure circuit breaker for primary/fallback LLM providers."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import logging
from threading import Lock
import time
from typing import Callable


logger = logging.getLogger(__name__)

TRIP_ELIGIBLE_CODES = frozenset({
    "LLM_PROVIDER_ERROR",
    "LLM_RATE_LIMITED",
    "LLM_NETWORK_ERROR",
    "LLM_PROVIDER_RATE_LIMITED",
})


class CircuitState(StrEnum):
    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


@dataclass(slots=True)
class _ProviderCircuit:
    state: CircuitState = CircuitState.CLOSED
    consecutive_failures: int = 0
    opened_at: float = 0.0
    probe_in_flight: bool = False


class ProviderCircuitBreaker:
    """Fast-fail sustained upstream outages to fallback and auto-probe recovery."""

    def __init__(
        self,
        *,
        failure_threshold: int = 3,
        recovery_timeout_seconds: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if failure_threshold < 1:
            raise ValueError("failure_threshold must be at least 1")
        if recovery_timeout_seconds <= 0:
            raise ValueError("recovery_timeout_seconds must be positive")
        self.failure_threshold = failure_threshold
        self.recovery_timeout_seconds = recovery_timeout_seconds
        self.clock = clock
        self._lock = Lock()
        self._circuits: dict[str, _ProviderCircuit] = {}

    def state(self, provider: str) -> CircuitState:
        with self._lock:
            circuit = self._circuits.get(provider)
            if circuit is None:
                return CircuitState.CLOSED
            if (
                circuit.state == CircuitState.OPEN
                and self.clock() - circuit.opened_at >= self.recovery_timeout_seconds
            ):
                return CircuitState.HALF_OPEN
            return circuit.state

    def allow_request(self, provider: str) -> bool:
        now = self.clock()
        with self._lock:
            circuit = self._circuits.setdefault(provider, _ProviderCircuit())
            if circuit.state == CircuitState.CLOSED:
                return True
            if circuit.state == CircuitState.OPEN:
                if now - circuit.opened_at >= self.recovery_timeout_seconds:
                    circuit.state = CircuitState.HALF_OPEN
                    circuit.probe_in_flight = True
                    logger.info(
                        "LLM circuit breaker entering HALF_OPEN probe provider=%s", provider
                    )
                    return True
                return False
            # HALF_OPEN: permit only one probe request at a time
            if not circuit.probe_in_flight:
                circuit.probe_in_flight = True
                return True
            return False

    def record_success(self, provider: str) -> None:
        with self._lock:
            circuit = self._circuits.setdefault(provider, _ProviderCircuit())
            was_degraded = circuit.state != CircuitState.CLOSED
            circuit.state = CircuitState.CLOSED
            circuit.consecutive_failures = 0
            circuit.probe_in_flight = False
            if was_degraded:
                logger.info("LLM circuit breaker recovered to CLOSED provider=%s", provider)

    def record_failure(self, provider: str, error_code: str | None) -> None:
        if error_code not in TRIP_ELIGIBLE_CODES:
            with self._lock:
                circuit = self._circuits.get(provider)
                if circuit is not None and circuit.state == CircuitState.HALF_OPEN:
                    circuit.probe_in_flight = False
            return
        now = self.clock()
        with self._lock:
            circuit = self._circuits.setdefault(provider, _ProviderCircuit())
            circuit.consecutive_failures += 1
            circuit.probe_in_flight = False
            if (
                circuit.state == CircuitState.HALF_OPEN
                or circuit.consecutive_failures >= self.failure_threshold
            ):
                circuit.state = CircuitState.OPEN
                circuit.opened_at = now
                logger.warning(
                    "LLM circuit breaker tripped OPEN provider=%s failures=%s cooldown_s=%s",
                    provider,
                    circuit.consecutive_failures,
                    self.recovery_timeout_seconds,
                )


_default_breaker: ProviderCircuitBreaker | None = None
_default_lock = Lock()


def get_shared_circuit_breaker(
    *, failure_threshold: int = 3, recovery_timeout_seconds: float = 30.0
) -> ProviderCircuitBreaker:
    global _default_breaker
    if _default_breaker is None:
        with _default_lock:
            if _default_breaker is None:
                _default_breaker = ProviderCircuitBreaker(
                    failure_threshold=failure_threshold,
                    recovery_timeout_seconds=recovery_timeout_seconds,
                )
    return _default_breaker
