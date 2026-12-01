"""In-process abuse limits: a sliding-window rate limiter and a concurrency gate.

The service runs as ONE uvicorn process on a 2 GB box, so in-memory state is
enough and needs no Redis. If it ever runs more than one worker, each worker
gets its own counters and the effective limits multiply by the worker count.
"""

from __future__ import annotations

import asyncio
import ipaddress
import math
import time
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import HTTPException, Request


class Busy(Exception):
    """The gate has no free slot within the wait budget."""


def too_many(retry_after: float, detail: str = "too many requests") -> HTTPException:
    return HTTPException(
        status_code=429,
        detail=detail,
        headers={"Retry-After": str(max(1, math.ceil(retry_after)))},
    )


class SlidingWindowLimiter:
    """At most `limit` hits per `window_s` seconds per key."""

    def __init__(self, limit: int, window_s: float, max_keys: int = 10_000):
        self.limit = limit
        self.window_s = window_s
        self.max_keys = max_keys
        self._hits: dict[str, deque[float]] = {}

    def hit(self, key: str, now: float | None = None) -> float | None:
        """Record a hit. Returns None when allowed, or the seconds to wait."""
        now = time.monotonic() if now is None else now
        cutoff = now - self.window_s
        q = self._hits.get(key)
        if q is None:
            if len(self._hits) >= self.max_keys:
                self._prune(cutoff)
            q = self._hits[key] = deque()
        while q and q[0] <= cutoff:
            q.popleft()
        if len(q) >= self.limit:
            return q[0] + self.window_s - now
        q.append(now)
        return None

    def _prune(self, cutoff: float) -> None:
        for key in [k for k, q in self._hits.items() if not q or q[-1] <= cutoff]:
            del self._hits[key]
        # Still full (a flood of distinct keys): drop the oldest half.
        if len(self._hits) >= self.max_keys:
            for key in list(self._hits)[: self.max_keys // 2]:
                del self._hits[key]

    def reset(self) -> None:
        self._hits.clear()


class ConcurrencyGate:
    """Caps how many heavy jobs run at once, with a short bounded queue.

    `slots` jobs run; up to `max_waiting` more wait at most `wait_s` seconds for a
    slot; anyone else is turned away at once. The semaphore is rebuilt if the
    event loop changes (tests start a new loop per client)."""

    def __init__(self, slots: int, max_waiting: int, wait_s: float):
        self.slots = slots
        self.max_waiting = max_waiting
        self.wait_s = wait_s
        self._sem: asyncio.Semaphore | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._waiting = 0

    def _semaphore(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        if self._sem is None or self._loop is not loop:
            self._sem, self._loop, self._waiting = asyncio.Semaphore(self.slots), loop, 0
        return self._sem

    @asynccontextmanager
    async def slot(self) -> AsyncIterator[None]:
        sem = self._semaphore()
        if sem.locked():
            if self._waiting >= self.max_waiting:
                raise Busy()
            self._waiting += 1
            try:
                await asyncio.wait_for(sem.acquire(), timeout=self.wait_s)
            except asyncio.TimeoutError:
                raise Busy() from None
            finally:
                self._waiting -= 1
        else:
            await sem.acquire()
        try:
            yield
        finally:
            sem.release()

    def reset(self) -> None:
        self._sem, self._loop, self._waiting = None, None, 0


def client_ip(request: Request) -> str:
    """The caller's IP, as the key for per-IP limits. Behind the reverse proxy
    this is the forwarded address, because uvicorn's proxy-headers support
    rewrites request.client (see FORWARDED_ALLOW_IPS in the Dockerfile)."""
    return ip_key(request.client.host if request.client else "unknown")


def ip_key(host: str) -> str:
    """One rate-limit key per IPv4 address or per IPv6 /64. A single home or
    server connection is handed a whole /64, so counting each IPv6 address on
    its own would give one caller an endless supply of fresh limits."""
    try:
        ip = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return host
    if ip.version == 6:
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network((int(ip) >> 64 << 64, 64)))
    return str(ip)
