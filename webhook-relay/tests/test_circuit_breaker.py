"""
Tests for the per-endpoint circuit breaker.

Uses fakeredis.FakeRedis (supports EVAL + Lua) for fast, isolated tests.

State machine tested:
  CLOSED → (failure_threshold consecutive failures) → OPEN
  OPEN → (after open_seconds TTL) → HALF-OPEN (probes allowed)
  HALF-OPEN → (probe succeeds) → CLOSED
  HALF-OPEN → (probe fails) → OPEN again

Key behaviors:
- allow_request returns 'closed', 'probe', or 'open'
- record_success resets ALL state (fail counter + open sentinel)
- record_failure at threshold atomically opens the circuit
- Multiple workers see consistent state (all go through the same Redis keys)
"""

import uuid

import fakeredis
import pytest

from app.services.circuit_breaker import (
    allow_request,
    get_breaker_state,
    record_failure,
    record_success,
)


@pytest.fixture()
def r() -> fakeredis.FakeRedis:
    """Isolated in-process fake Redis per test."""
    return fakeredis.FakeRedis(decode_responses=True)


@pytest.fixture()
def endpoint_id() -> uuid.UUID:
    return uuid.uuid4()


class TestCircuitBreakerClosed:
    def test_new_endpoint_is_closed(self, r, endpoint_id):
        """With no history, breaker starts in closed state."""
        assert get_breaker_state(r, endpoint_id) == "closed"

    def test_allow_request_closed(self, r, endpoint_id):
        """allow_request returns 'closed' when no open sentinel exists."""
        state = allow_request(r, endpoint_id, failure_threshold=3, open_seconds=60, half_open_max=1)
        assert state == "closed"

    def test_failures_below_threshold_stay_closed(self, r, endpoint_id):
        """Failures below the threshold do not open the circuit."""
        for _ in range(2):
            record_failure(r, endpoint_id, failure_threshold=3, open_seconds=60)
        assert get_breaker_state(r, endpoint_id) == "closed"

    def test_failure_count_increments(self, r, endpoint_id):
        """record_failure returns the updated consecutive failure count."""
        count1 = record_failure(r, endpoint_id, failure_threshold=5, open_seconds=60)
        count2 = record_failure(r, endpoint_id, failure_threshold=5, open_seconds=60)
        assert count1 == 1
        assert count2 == 2

    def test_success_resets_failure_count(self, r, endpoint_id):
        """record_success after failures resets state back to closed."""
        record_failure(r, endpoint_id, failure_threshold=5, open_seconds=60)
        record_failure(r, endpoint_id, failure_threshold=5, open_seconds=60)
        record_success(r, endpoint_id)
        assert get_breaker_state(r, endpoint_id) == "closed"
        # Counter should be reset: next failure starts from 1
        count = record_failure(r, endpoint_id, failure_threshold=5, open_seconds=60)
        assert count == 1


class TestCircuitBreakerOpens:
    def test_opens_at_threshold(self, r, endpoint_id):
        """Circuit opens when failure count reaches the threshold."""
        for _ in range(3):
            record_failure(r, endpoint_id, failure_threshold=3, open_seconds=60)
        assert get_breaker_state(r, endpoint_id) == "open"

    def test_allow_request_returns_open(self, r, endpoint_id):
        """allow_request returns 'open' when the circuit is open."""
        for _ in range(3):
            record_failure(r, endpoint_id, failure_threshold=3, open_seconds=60)

        state = allow_request(r, endpoint_id, failure_threshold=3, open_seconds=60, half_open_max=1)
        assert state == "open"

    def test_success_from_open_closes_circuit(self, r, endpoint_id):
        """record_success from any state resets to closed."""
        for _ in range(3):
            record_failure(r, endpoint_id, failure_threshold=3, open_seconds=60)
        assert get_breaker_state(r, endpoint_id) == "open"

        record_success(r, endpoint_id)
        assert get_breaker_state(r, endpoint_id) == "closed"


class TestCircuitBreakerHalfOpen:
    def test_half_open_probe_allowed(self, r, endpoint_id):
        """
        When the open window expires (simulated by deleting open key),
        the circuit enters HALF-OPEN. The first allow_request call returns 'probe'.
        """
        # Open the circuit
        for _ in range(3):
            record_failure(r, endpoint_id, failure_threshold=3, open_seconds=60)

        assert get_breaker_state(r, endpoint_id) == "open"

        # Simulate the open window expiring by deleting the open key
        # (fakeredis TTLs don't auto-expire in tests without sleeping)
        from app.services.circuit_breaker import _open_key
        r.delete(_open_key(endpoint_id))

        assert get_breaker_state(r, endpoint_id, failure_threshold=3) == "half_open"

        # First call: probe slot available
        state = allow_request(r, endpoint_id, failure_threshold=3, open_seconds=60, half_open_max=1)
        assert state == "probe"

        # Second call: probe budget exhausted
        state2 = allow_request(r, endpoint_id, failure_threshold=3, open_seconds=60, half_open_max=1)
        assert state2 == "open"

    def test_probe_success_closes_circuit(self, r, endpoint_id):
        """After a successful probe in half-open, record_success closes the circuit fully."""
        for _ in range(3):
            record_failure(r, endpoint_id, failure_threshold=3, open_seconds=60)

        from app.services.circuit_breaker import _open_key
        r.delete(_open_key(endpoint_id))

        # Send a probe
        state = allow_request(r, endpoint_id, failure_threshold=3, open_seconds=60, half_open_max=1)
        assert state == "probe"

        # Probe succeeds
        record_success(r, endpoint_id)
        assert get_breaker_state(r, endpoint_id) == "closed"

    def test_probe_failure_reopens_circuit(self, r, endpoint_id):
        """After a failing probe in half-open, record_failure re-opens the circuit."""
        for _ in range(3):
            record_failure(r, endpoint_id, failure_threshold=3, open_seconds=60)

        from app.services.circuit_breaker import _open_key
        r.delete(_open_key(endpoint_id))

        state = allow_request(r, endpoint_id, failure_threshold=3, open_seconds=60, half_open_max=1)
        assert state == "probe"

        # Probe fails
        record_failure(r, endpoint_id, failure_threshold=3, open_seconds=60)
        assert get_breaker_state(r, endpoint_id) == "open"


class TestCircuitBreakerIsolation:
    def test_different_endpoints_isolated(self, r):
        """Circuit state for endpoint A does not affect endpoint B."""
        ep_a = uuid.uuid4()
        ep_b = uuid.uuid4()

        for _ in range(3):
            record_failure(r, ep_a, failure_threshold=3, open_seconds=60)

        assert get_breaker_state(r, ep_a) == "open"
        assert get_breaker_state(r, ep_b) == "closed"

    def test_record_success_only_resets_own_endpoint(self, r):
        """record_success on endpoint A does not change state of endpoint B."""
        ep_a = uuid.uuid4()
        ep_b = uuid.uuid4()

        for _ in range(3):
            record_failure(r, ep_b, failure_threshold=3, open_seconds=60)

        record_success(r, ep_a)

        assert get_breaker_state(r, ep_b) == "open"
        assert get_breaker_state(r, ep_a) == "closed"


class TestCircuitBreakerTTLAndReset:
    def test_fail_key_has_ttl_and_refreshes(self, r, endpoint_id):
        """cb:fail has an expiration TTL and refreshes on each failure."""
        from app.services.circuit_breaker import _fail_key

        record_failure(r, endpoint_id, failure_threshold=5, open_seconds=60)
        ttl1 = r.ttl(_fail_key(endpoint_id))
        assert ttl1 > 0
        assert ttl1 <= 600

        # Second failure refreshes TTL
        record_failure(r, endpoint_id, failure_threshold=5, open_seconds=60)
        ttl2 = r.ttl(_fail_key(endpoint_id))
        assert ttl2 > 0

    def test_success_while_closed_resets_failure_count(self, r, endpoint_id):
        """A success while closed resets cb:fail to prevent stale failures from accumulating."""
        from app.services.circuit_breaker import _fail_key

        # 2 failures (< threshold 5)
        record_failure(r, endpoint_id, failure_threshold=5, open_seconds=60)
        record_failure(r, endpoint_id, failure_threshold=5, open_seconds=60)
        assert r.exists(_fail_key(endpoint_id)) == 1

        # Successful delivery occurs
        record_success(r, endpoint_id)
        assert r.exists(_fail_key(endpoint_id)) == 0
        assert get_breaker_state(r, endpoint_id) == "closed"


class TestCircuitBreakerConcurrency:
    def test_concurrent_half_open_probes_only_one_winner(self, r, endpoint_id):
        """
        When multiple workers concurrently call allow_request during HALF-OPEN,
        exactly ONE worker acquires the probe lock via SET NX EX ('probe'),
        and all other workers are rejected ('open').
        """
        import concurrent.futures
        from app.services.circuit_breaker import _open_key

        # Trip the breaker into OPEN
        for _ in range(3):
            record_failure(r, endpoint_id, failure_threshold=3, open_seconds=60)

        # Transition to HALF-OPEN (open sentinel expires)
        r.delete(_open_key(endpoint_id))
        assert get_breaker_state(r, endpoint_id, failure_threshold=3) == "half_open"

        # 10 concurrent workers call allow_request simultaneously
        results = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
            futures = [
                executor.submit(
                    allow_request,
                    r,
                    endpoint_id,
                    failure_threshold=3,
                    open_seconds=60,
                    probe_seconds=30,
                )
                for _ in range(10)
            ]
            for f in concurrent.futures.as_completed(futures):
                results.append(f.result())

        # Exactly 1 'probe' and 9 'open'
        assert results.count("probe") == 1
        assert results.count("open") == 9
