"""G7.4 security primitives — fixed-window rate limits and CSRF tokens.

The limiter is process-local (matching the single-worker demo stack).  A
multi-worker deployment must move the bucket store to Redis; the interface
is deliberately narrow so that swap is mechanical.

CSRF tokens are derived from the session token with HMAC, so the browser
needs no second server-side store and every session gets a distinct value.
"""

from __future__ import annotations

import hashlib
import hmac
import threading
import time
from typing import Optional


class RateLimiter:
    """Thread-safe fixed-window counter keyed by caller + configured limit."""

    def __init__(self) -> None:
        self._buckets: dict[str, tuple[int, int]] = {}
        self._lock = threading.Lock()

    def reset(self) -> None:
        """Test hook — production never calls this."""
        with self._lock:
            self._buckets.clear()

    def allow(self, key: str, *, limit: int, window_s: int,
              now: Optional[float] = None) -> bool:
        if limit <= 0 or window_s <= 0:
            raise ValueError("limit and window_s must be positive")
        current = int(time.monotonic() if now is None else now)
        window = current // window_s
        bucket_key = f"{key}|{limit}|{window_s}"
        with self._lock:
            if len(self._buckets) > 10_000:
                self._buckets = {
                    name: value for name, value in self._buckets.items()
                    if value[0] == window
                }
            stored = self._buckets.get(bucket_key)
            if stored is None or stored[0] != window:
                self._buckets[bucket_key] = (window, 1)
                return True
            if stored[1] >= limit:
                return False
            self._buckets[bucket_key] = (stored[0], stored[1] + 1)
            return True


rate_limiter = RateLimiter()


def csrf_token(secret: str, session_token: str) -> str:
    if not secret or not session_token:
        raise ValueError("CSRF derivation needs a secret and a session token")
    return hmac.new(
        secret.encode("utf-8"),
        b"csrf:" + session_token.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()


def verify_csrf(secret: str, session_token: str, provided: str) -> bool:
    if not provided or not secret or not session_token:
        return False
    expected = csrf_token(secret, session_token)
    return hmac.compare_digest(expected, provided)
