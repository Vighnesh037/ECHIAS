"""Process-local resilience policy for the configured HIP endpoints."""

import re
from collections.abc import Callable, Hashable
from dataclasses import dataclass
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit

TRANSIENT_FAILURES = frozenset({"timeout", "connection_error", "unavailable", "provider_error"})
AUTHORITY = re.compile(r"(?:\[[0-9a-fA-F:.]+\]|[a-zA-Z0-9._-]+)(?::[0-9]{1,5})?")


@dataclass(eq=False, slots=True)
class _Lease:
    key: Hashable
    generation: int
    probe: bool
    finished: bool = False


@dataclass(slots=True)
class _Provider:
    failures: int = 0
    generation: int = 0
    retry_after: float | None = None
    probe: _Lease | None = None


class CircuitBreaker:
    """Count completed transient failures and limit recovery to one probe."""

    def __init__(
        self,
        failure_threshold: int = 2,
        cooldown: float = 10.0,
        *,
        clock: Callable[[], float] = monotonic,
    ):
        if failure_threshold < 1 or cooldown <= 0:
            raise ValueError("Circuit-breaker threshold and cooldown must be positive")
        self._threshold = failure_threshold
        self._cooldown = cooldown
        self._clock = clock
        self._providers: dict[Hashable, _Provider] = {}
        self._lock = Lock()

    def permit(self, key: Hashable) -> _Lease | None:
        with self._lock:
            provider = self._providers.setdefault(key, _Provider())
            if provider.retry_after is None:
                return _Lease(key, provider.generation, False)
            if self._clock() < provider.retry_after or provider.probe is not None:
                return None
            lease = _Lease(key, provider.generation, True)
            provider.probe = lease
            return lease

    def record(self, lease: _Lease, status: str) -> None:
        with self._lock:
            provider = self._providers[lease.key]
            if lease.finished:
                return
            lease.finished = True
            # A result started before the circuit opened cannot affect recovery.
            if lease.generation != provider.generation:
                return
            if lease.probe:
                if provider.probe is not lease:
                    return
                provider.probe = None
                provider.generation += 1
                if status in TRANSIENT_FAILURES:
                    provider.retry_after = self._clock() + self._cooldown
                else:
                    provider.retry_after = None
                    provider.failures = 0
            elif status in TRANSIENT_FAILURES:
                provider.failures += 1
                if provider.failures >= self._threshold:
                    provider.retry_after = self._clock() + self._cooldown
                    provider.generation += 1
            else:
                provider.failures = 0

    def abandon(self, lease: _Lease) -> None:
        with self._lock:
            provider = self._providers[lease.key]
            if lease.finished:
                return
            lease.finished = True
            if provider.probe is lease:
                provider.probe = None


def validate_provider_base_url(url: str) -> str:
    """Validate a deployment-configured HTTP(S) base before adding a route."""
    if (not isinstance(url, str) or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in url)
            or any(char in url for char in "\\?#")):
        raise ValueError("Invalid provider base URL")
    parts = urlsplit(url)
    if (parts.scheme not in ("http", "https") or not parts.hostname
            or not AUTHORITY.fullmatch(parts.netloc) or parts.port == 0):
        raise ValueError("Invalid provider base URL")
    return url.rstrip("/")
