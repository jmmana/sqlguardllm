"""Optional, process-local signed webhook alerts for repeated policy denials."""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import http.client
import json
import math
import os
import queue
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from sqlguardllm.audit import AuditEvent
from sqlguardllm.result import ViolationCode


@dataclass
class _Window:
    times: deque[float] = field(default_factory=deque)
    muted_until: float = 0.0


class WebhookAlerts:
    """One asynchronous delivery worker. Share this instance across guards in a process."""

    def __init__(
        self,
        destination: str,
        *,
        secret_env: str,
        codes: Iterable[str],
        threshold: int = 5,
        window: int = 600,
        cooldown: int = 600,
        capacity: int = 256,
        max_groups: int = 4096,
        timeout: float = 3.0,
    ) -> None:
        url = urlsplit(destination)
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username is not None
            or url.password is not None
            or url.fragment
        ):
            raise ValueError("destination must be an HTTPS URL without credentials or fragment")
        self._host = url.hostname
        self._port = url.port or 443
        self._path = (url.path or "/") + ("?" + url.query if url.query else "")
        self._key = os.environ.get(secret_env, "").encode()
        if len(self._key) < 32:
            raise ValueError("signing secret must contain at least 32 bytes")
        if any(
            type(n) is not int or n < 1 for n in (threshold, window, cooldown, capacity, max_groups)
        ):
            raise ValueError("threshold, window, cooldown and capacities must be positive integers")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be positive and finite")
        self._codes = frozenset(ViolationCode(c).value for c in codes)
        if not self._codes:
            raise ValueError("select at least one violation code")
        self._threshold, self._window, self._cooldown = threshold, window, cooldown
        self._timeout, self._max_groups = timeout, max_groups
        self._groups: dict[tuple[str, str], _Window] = {}
        self._lock = threading.Lock()
        self._closed = False
        self._dropped = self._failed = self._sent = 0
        self._outbox: queue.Queue[bytes | None] = queue.Queue(capacity)
        self._worker = threading.Thread(
            target=self._deliver, daemon=True, name="sqlguardllm-webhook"
        )
        self._worker.start()

    def sink(
        self, *, tenant: str | None = None, agent: str | None = None
    ) -> Callable[[AuditEvent], None]:
        """Bind trusted backend identifiers; return a callable for AuditLog."""
        identity = json.dumps([tenant, agent], ensure_ascii=True).encode()
        correlation = hmac.new(self._key, b"group\x00" + identity, hashlib.sha256).hexdigest()

        def receive(event: AuditEvent) -> None:
            if event.allowed:
                return
            with self._lock:
                for rule in self._codes.intersection(event.violation_codes):
                    self._count(rule, correlation, time.monotonic())

        return receive

    def _count(self, rule: str, correlation: str, now: float) -> None:
        if self._closed:
            self._dropped += 1
            return
        key = rule, correlation
        if key not in self._groups and len(self._groups) >= self._max_groups:
            for old_key, group in self._groups.items():
                if group.muted_until <= now and (
                    not group.times or group.times[-1] <= now - self._window
                ):
                    del self._groups[old_key]
                    break
            else:
                self._dropped += 1
                return
        group = self._groups.setdefault(key, _Window())
        if now < group.muted_until:
            return
        while group.times and group.times[0] <= now - self._window:
            group.times.popleft()
        group.times.append(now)
        if len(group.times) < self._threshold:
            return
        payload = json.dumps(
            dict(
                version=1,
                event_id=str(uuid.uuid4()),
                rule=rule,
                count=len(group.times),
                window_seconds=self._window,
                correlation_id=correlation,
            ),
            separators=(",", ":"),
        ).encode()
        group.times.clear()
        try:
            self._outbox.put_nowait(payload)
        except queue.Full:
            self._dropped += 1
        else:
            group.muted_until = now + self._cooldown

    def stats(self) -> dict[str, int]:
        with self._lock:
            return dict(sent=self._sent, failed=self._failed, dropped=self._dropped)

    def close(self) -> None:
        """Stop accepting events, drain queued alerts and wait for delivery attempts."""
        with self._lock:
            first = not self._closed
            self._closed = True
        if first:
            self._outbox.put(None)
        self._worker.join()

    def _deliver(self) -> None:
        while (body := self._outbox.get()) is not None:
            success = False
            for attempt in range(3):
                with contextlib.suppress(OSError, http.client.HTTPException):
                    success = self._post(body)
                if success:
                    break
                if attempt < 2:
                    time.sleep(0.1 * 2**attempt)
            with self._lock:
                if success:
                    self._sent += 1
                else:
                    self._failed += 1

    def _post(self, body: bytes) -> bool:
        timestamp = str(int(time.time()))
        signature = hmac.new(
            self._key, timestamp.encode() + b"." + body, hashlib.sha256
        ).hexdigest()
        conn = http.client.HTTPSConnection(self._host, self._port, timeout=self._timeout)
        try:
            conn.request(
                "POST",
                self._path,
                body,
                {
                    "Content-Type": "application/json",
                    "X-SQLGuard-Timestamp": timestamp,
                    "X-SQLGuard-Signature": "v1=" + signature,
                },
            )
            return 200 <= conn.getresponse().status < 300
        finally:
            conn.close()
