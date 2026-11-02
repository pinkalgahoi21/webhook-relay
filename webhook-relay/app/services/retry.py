"""
Exponential backoff with full jitter and retry decision logic.

Algorithm: Full Jitter (AWS Architecture recommendation)
- Prevents the "Thundering Herd" problem when a downstream receiver recovers from an outage.
- Without jitter, all failed deliveries would retry at the exact same exponential intervals
  (10s, 20s, 40s), immediately re-saturating the recovering receiver.
- Full jitter uniformly spreads retries in the interval [0, min(max_delay, base_delay * 2^(attempt - 1))].

Clock and random generators are injectable for deterministic testing.
"""

import random
from datetime import datetime, timedelta, timezone
from typing import Callable

from app.config import settings


def compute_backoff_delay(
    attempt: int,
    base_delay: float | None = None,
    max_delay: float | None = None,
    rng: Callable[[float, float], float] = random.uniform,
) -> float:
    """
    Compute delay seconds for the given attempt using exponential backoff with full jitter.

    Args:
        attempt: Attempt number (1-indexed).
        base_delay: Initial delay in seconds (defaults to settings.retry_base_delay).
        max_delay: Maximum delay ceiling in seconds (defaults to settings.retry_max_delay).
        rng: Random uniform generator function (mockable for tests).

    Returns:
        float: Delay duration in seconds [0.0, cap].
    """
    base = base_delay if base_delay is not None else settings.retry_base_delay
    cap = max_delay if max_delay is not None else settings.retry_max_delay

    # Exponential growth: base * 2^(attempt - 1)
    # E.g. attempt 1: 10 * 2^0 = 10s
    #      attempt 2: 10 * 2^1 = 20s
    #      attempt 3: 10 * 2^2 = 40s
    # The exponent is clamped: 2**1100 cannot be converted to float (OverflowError), and any
    # realistic cap is reached long before 2**64 anyway.
    exp_factor = 2 ** min(max(0, attempt - 1), 64)
    calculated = base * exp_factor
    sleep_cap = min(cap, calculated)

    # Full jitter: uniform random in [0, sleep_cap]
    return rng(0.0, sleep_cap)


def compute_next_attempt_time(
    attempt: int,
    now: datetime | None = None,
    base_delay: float | None = None,
    max_delay: float | None = None,
    rng: Callable[[float, float], float] = random.uniform,
) -> datetime:
    """
    Calculate the next_attempt_at timestamp based on backoff delay.
    """
    now = now or datetime.now(timezone.utc)
    delay_seconds = compute_backoff_delay(
        attempt=attempt,
        base_delay=base_delay,
        max_delay=max_delay,
        rng=rng,
    )
    return now + timedelta(seconds=delay_seconds)


def should_retry(attempt: int, max_attempts: int | None = None) -> bool:
    """
    Determine if a failed delivery is eligible for another attempt.

    Returns:
        bool: True if attempt < max_attempts, False if retry budget exhausted.
    """
    limit = max_attempts if max_attempts is not None else settings.retry_max_attempts
    return attempt < limit


def compute_breaker_deferral(
    now: datetime | None = None,
    open_seconds: float | None = None,
    jitter_fraction: float = 0.25,
    rng: Callable[[float, float], float] = random.uniform,
) -> datetime:
    """
    When to retry a delivery that was skipped because its endpoint's breaker is OPEN.

    Waits out the open window plus up to `jitter_fraction` extra, so deliveries that were
    deferred together do not all wake at the same instant and hit a recovering receiver.
    """
    now = now or datetime.now(timezone.utc)
    base = open_seconds if open_seconds is not None else settings.breaker_open_seconds
    return now + timedelta(seconds=base + rng(0.0, base * jitter_fraction))