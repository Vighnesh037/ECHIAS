"""Regression coverage for the per-HIP retrieval circuit."""
from concurrent.futures import ThreadPoolExecutor

import pytest

from federation_policy import CircuitBreaker, validate_provider_base_url

HIP = ("HIP-1", "http://127.0.0.1:8001")
OTHER = ("HIP-2", "http://127.0.0.1:8002")


@pytest.fixture
def circuit():
    now = [0.0]
    return CircuitBreaker(clock=lambda: now[0]), now


def complete(breaker, status, key=HIP):
    lease = breaker.permit(key)
    assert lease is not None
    breaker.record(lease, status)


def test_two_consecutive_transient_failures_open_only_the_affected_provider(circuit):
    breaker, now = circuit
    complete(breaker, "timeout")
    complete(breaker, "invalid_response")
    complete(breaker, "unavailable")
    complete(breaker, "connection_error")
    assert breaker.permit(HIP) is None
    assert breaker.permit(OTHER) is not None
    now[0] = 9.99
    assert breaker.permit(HIP) is None
    now[0] = 10.0
    assert breaker.permit(HIP) is not None


def test_only_one_half_open_probe_can_run(circuit):
    breaker, now = circuit
    complete(breaker, "timeout")
    complete(breaker, "provider_error")
    now[0] = 10
    with ThreadPoolExecutor(max_workers=8) as pool:
        leases = list(pool.map(breaker.permit, [HIP] * 20))
    available = [lease for lease in leases if lease is not None]
    assert len(available) == 1
    breaker.record(available[0], "success")
    assert breaker.permit(HIP) is not None


def test_stale_result_cancellation_and_failed_probe_do_not_corrupt_recovery(circuit):
    breaker, now = circuit
    stale = breaker.permit(HIP)
    complete(breaker, "timeout")
    complete(breaker, "timeout")
    breaker.record(stale, "success")
    assert breaker.permit(HIP) is None

    now[0] = 10
    cancelled = breaker.permit(HIP)
    assert cancelled is not None
    breaker.abandon(cancelled)
    replacement = breaker.permit(HIP)
    assert replacement is not None
    breaker.record(cancelled, "success")
    assert breaker.permit(HIP) is None
    breaker.record(replacement, "unavailable")
    assert breaker.permit(HIP) is None

    now[0] = 20
    complete(breaker, "success")
    breaker.record(stale, "timeout")
    complete(breaker, "timeout")
    assert breaker.permit(HIP) is not None


@pytest.mark.parametrize("url", [
    "ftp://hip.test", "//hip.test", "http://", "http://hip.test:0",
    "http://hip,test", "http://hip.test:65536", "http://hip.test:no", "http://hip.test:",
    "http://user:pass@hip.test", "http://hip.test/path?next=x", "http://hip.test/#x",
    "http://hip.test/?", "http://hip.test/\r\n", r"http://other.test\hip.test", "http://[::1]extra",
])
def test_rejects_invalid_provider_base_urls(url):
    with pytest.raises(ValueError):
        validate_provider_base_url(url)


@pytest.mark.parametrize(("url", "base"), [
    ("http://127.0.0.1:8001/", "http://127.0.0.1:8001"),
    ("https://hip.test/api/v1/", "https://hip.test/api/v1"),
    ("http://[::1]:8001", "http://[::1]:8001"),
])
def test_accepts_deployment_urls(url, base):
    assert validate_provider_base_url(url) == base
