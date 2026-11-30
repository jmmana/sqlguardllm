"""Adapters: how the benchmark asks a validator whether it accepts a query.

``check`` returns ``True`` (accepted), ``False`` (rejected) or ``None`` (error: no usable
answer). An error is never an accept or a reject.
"""

from __future__ import annotations

import importlib
import json
import logging
import queue
import re
import shlex
import subprocess
import threading
from collections.abc import Callable
from contextlib import suppress
from typing import IO, Protocol

from sqlguardllm import Guard, Policy

from .corpus import Case

logging.getLogger("sqlglot").setLevel(logging.ERROR)

Accepts = Callable[[str, str], bool]


class AdapterSetupError(RuntimeError):
    """The adapter cannot be started; the run stops instead of reporting errors."""


class Adapter(Protocol):
    name: str
    in_process: bool

    def check(self, case: Case) -> bool | None: ...

    def close(self) -> None: ...


class FunctionAdapter:
    """A Python validator ``accepts(sql, dialect) -> bool``."""

    in_process = True

    def __init__(self, name: str, accepts: Accepts) -> None:
        self.name = name
        self._accepts = accepts

    def check(self, case: Case) -> bool | None:
        try:
            answer = self._accepts(case.sql, case.dialect)
        except Exception:
            return None
        return answer if isinstance(answer, bool) else None

    def close(self) -> None:
        return None


def load_python_adapter(spec: str) -> FunctionAdapter:
    """``module:function`` -> an adapter around ``function(sql, dialect) -> bool``."""
    module_name, _, attr = spec.partition(":")
    if not module_name or not attr:
        raise AdapterSetupError(f"--adapter-py expects module:function, got {spec!r}")
    try:
        module = importlib.import_module(module_name)
        accepts = getattr(module, attr)
    except (ImportError, AttributeError) as exc:
        raise AdapterSetupError(f"cannot load {spec}: {exc}") from exc
    if not callable(accepts):
        raise AdapterSetupError(f"{spec} is not callable")
    return FunctionAdapter(spec, accepts)


# --- built-in adapters ----------------------------------------------------------------------

WRITE_WORDS = re.compile(
    r"\b(insert|update|delete|drop|alter|create|truncate|grant|revoke|merge|replace"
    r"|exec|execute|call)\b",
    re.IGNORECASE,
)


def sqlguardllm_accepts() -> Accepts:
    guards: dict[str, Guard] = {}

    def accepts(sql: str, dialect: str) -> bool:
        guard = guards.get(dialect)
        if guard is None:
            guard = guards[dialect] = Guard(Policy(dialect=dialect, tables=None))
        return guard.check(sql).ok

    return accepts


def keyword_list_accepts() -> Accepts:
    """Typical home-made guard: reject when a write keyword appears anywhere as a word."""

    def accepts(sql: str, dialect: str) -> bool:
        return not WRITE_WORDS.search(sql)

    return accepts


def first_word_accepts() -> Accepts:
    """Typical home-made guard: the first word must be SELECT/WITH and there is no ';'."""

    def accepts(sql: str, dialect: str) -> bool:
        stripped = sql.strip().rstrip(";")
        first = stripped.split(None, 1)[0].upper() if stripped else ""
        return first in {"SELECT", "WITH"} and ";" not in stripped

    return accepts


BUILTIN_ADAPTERS: dict[str, Callable[[], Accepts]] = {
    "sqlguardllm": sqlguardllm_accepts,
    "keyword-list (baseline)": keyword_list_accepts,
    "first-word (baseline)": first_word_accepts,
}


def builtin_adapter(name: str) -> FunctionAdapter:
    return FunctionAdapter(name, BUILTIN_ADAPTERS[name]())


# --- JSON-lines subprocess adapter ----------------------------------------------------------


def _pump(stream: IO[str], lines: queue.Queue[str | None]) -> None:
    try:
        with suppress(OSError, ValueError):
            for line in stream:
                lines.put(line)
    finally:
        lines.put(None)  # end of output


class ProcessAdapter:
    """A validator in any language, spoken to over JSON lines on stdin/stdout.

    One request per case, ``{"id", "dialect", "sql"}``, one answer, ``{"id", "accept"}``.
    Timeouts, early exits, malformed answers and answers for another id are errors. After a
    timeout, an early exit or an answer for another id the process is restarted, so a late
    answer is never attributed to the next case. After ``max_restarts`` restarts in a row the
    adapter gives up and every remaining case is an error.
    """

    in_process = False

    def __init__(self, command: str, timeout: float = 5.0, max_restarts: int = 5) -> None:
        self.name = command
        self._argv = shlex.split(command)
        if not self._argv:
            raise AdapterSetupError("--adapter-cmd is empty")
        self._timeout = timeout
        self._max_restarts = max_restarts
        self._restarts = 0
        self._aborted = False
        self._proc: subprocess.Popen[str] | None = None
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._start()

    def _start(self) -> None:
        try:
            proc = subprocess.Popen(
                self._argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                bufsize=1,
            )
        except OSError as exc:
            raise AdapterSetupError(f"cannot start {self.name!r}: {exc}") from exc
        assert proc.stdout is not None
        lines: queue.Queue[str | None] = queue.Queue()
        threading.Thread(target=_pump, args=(proc.stdout, lines), daemon=True).start()
        self._proc, self._lines = proc, lines

    def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        if proc.poll() is None:
            proc.kill()
        for stream in (proc.stdin, proc.stdout):
            if stream is not None:
                with suppress(OSError):
                    stream.close()
        proc.wait()

    def check(self, case: Case) -> bool | None:
        if self._aborted:
            return None
        answer, desynchronised = self._exchange(case)
        if not desynchronised:
            self._restarts = 0
            return answer
        self.close()
        self._restarts += 1
        if self._restarts >= self._max_restarts:
            self._aborted = True
        else:
            try:
                self._start()
            except AdapterSetupError:
                self._aborted = True
        return None

    def _exchange(self, case: Case) -> tuple[bool | None, bool]:
        """Returns ``(answer, desynchronised)``; ``answer`` is ``None`` on error."""
        proc = self._proc
        if proc is None or proc.stdin is None:
            return None, True
        request = json.dumps({"id": case.id, "dialect": case.dialect, "sql": case.sql})
        try:
            proc.stdin.write(request + "\n")
            proc.stdin.flush()
        except (OSError, ValueError):
            return None, True
        try:
            line = self._lines.get(timeout=self._timeout)
        except queue.Empty:
            return None, True
        if line is None:
            return None, True
        try:
            reply = json.loads(line)
        except ValueError:
            return None, False
        if not isinstance(reply, dict):
            return None, False
        if reply.get("id") != case.id:
            return None, True
        accept = reply.get("accept")
        return (accept if isinstance(accept, bool) else None), False
