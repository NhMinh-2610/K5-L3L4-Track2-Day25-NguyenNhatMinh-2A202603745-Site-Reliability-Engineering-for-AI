"""Reliability hooks for the streaming chat gateway."""
from __future__ import annotations

import random
import threading
import time


CONFIG = {
    "primary_model": "main-large",
    "fallback_model": "fallback-small",
    "max_attempts": 2,
    "request_timeout_s": 2.0,
    "max_inflight": 13,
    "tenant_rate_per_s": 9.0,
    "tenant_burst": 15,
    "breaker_failure_threshold": 4,
    "breaker_reset_s": 2.0,
}


def backoff_delay(attempt: int, retry_after_s: float | None, rng: random.Random) -> float:
    """Full jitter on transient failures. A provider delay is a lower bound."""
    ceiling = min(0.2, 0.05 * 2 ** min(2, max(0, attempt - 1)))
    return max(0.0, retry_after_s or 0.0) + rng.uniform(0.0, ceiling)


def is_retryable(status: int) -> bool:
    """Only retry transient upstream failures within the interactive request."""
    return status in (502, 503, 504)


class CircuitBreaker:
    """One half-open probe per model. Ignore completions from older states."""

    def __init__(self, failure_threshold: int, reset_s: float):
        self.failure_threshold = failure_threshold
        self.reset_s = reset_s
        self.state = "closed"
        self.failures = 0
        self.reopen_at = 0.0
        self.generation = 0
        # The gateway calls allow and record on the same request thread.
        self.admission = threading.local()
        self.lock = threading.Lock()

    def allow(self) -> bool:
        with self.lock:
            if self.state == "open" and now() >= self.reopen_at:
                self.state = "half-open"
            elif self.state != "closed":
                return False
            self.admission.generation = self.generation
            return True

    def record(self, success: bool) -> None:
        with self.lock:
            if getattr(self.admission, "generation", None) != self.generation:
                return
            if success:
                if self.state == "half-open":
                    self.generation += 1
                self.state = "closed"
                self.failures = 0
            else:
                self.failures += 1
                if self.state == "half-open" or self.failures >= self.failure_threshold:
                    self.state = "open"
                    self.reopen_at = now() + self.reset_s
                    self.generation += 1


class TokenBucket:
    """One bucket per tenant. Refill and spend in the same critical section."""

    def __init__(self, rate_per_s: float, burst: int):
        self.rate_per_s = rate_per_s
        self.burst = burst
        self.tokens = float(burst)
        self.updated_at = now()
        self.lock = threading.Lock()

    def allow(self) -> bool:
        with self.lock:
            current = now()
            self.tokens = min(self.burst, self.tokens + (current - self.updated_at) * self.rate_per_s)
            self.updated_at = current
            if self.tokens < 1:
                return False
            self.tokens -= 1
            return True


def should_shed(inflight: int, recent_p95_ttft_ms: float | None) -> bool:
    """Bound the queue even before the gateway has collected latency samples."""
    return inflight >= CONFIG["max_inflight"]


def now() -> float:
    return time.monotonic()
