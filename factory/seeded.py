"""Recorded builder outputs for the deterministic demo.

These specimens replay a real run without calling a model, so anyone can watch
the gate hard-stop a defect for $0. The `retry-decorator` unit ships a planted
bug on attempt 1: it catches `BaseException`, which swallows KeyboardInterrupt
and turns a retry helper into something you cannot interrupt.

Two independent checks catch it, which is the point. `pattern.base-exception`
finds it by walking the AST, and `test_retry_does_not_swallow_keyboard_interrupt`
finds it by observing that an interrupted call gets retried three times instead
of propagating immediately. A single check can be gamed by a builder that learns
the rule. Two checks looking at different evidence is harder to satisfy
accidentally.
"""

from __future__ import annotations

_BACKOFF = '''"""Exponential backoff with optional jitter."""

from __future__ import annotations

import random


def compute_delay(
    attempt: int,
    *,
    base: float = 0.1,
    factor: float = 2.0,
    max_delay: float = 10.0,
    jitter: bool = True,
    rng: random.Random | None = None,
) -> float:
    """Delay before retry number `attempt` (1-indexed).

    Grows geometrically, clamps at `max_delay`, and optionally applies full
    jitter so a fleet of clients does not retry in lockstep.
    """
    if attempt < 1:
        raise ValueError("attempt must be >= 1")
    raw = base * (factor ** (attempt - 1))
    delay = min(raw, max_delay)
    if jitter:
        source = rng or random
        delay = source.uniform(0.0, delay)
    return delay
'''

_INIT = '''"""A small retry helper with exponential backoff."""

from .backoff import compute_delay
from .decorator import retry

__all__ = ["compute_delay", "retry"]
'''

# Attempt 1: catches BaseException. Reads fine, behaves badly.
_DECORATOR_BUGGY = '''"""Retry decorator."""

from __future__ import annotations

import functools
import time
from typing import Any, Callable, TypeVar

from .backoff import compute_delay

F = TypeVar("F", bound=Callable[..., Any])


def retry(
    attempts: int = 3,
    *,
    base: float = 0.1,
    factor: float = 2.0,
    max_delay: float = 10.0,
    jitter: bool = False,
    sleep: Callable[[float], None] = time.sleep,
) -> Callable[[F], F]:
    """Retry a callable with exponential backoff."""

    def decorate(fn: F) -> F:
        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            for n in range(1, attempts + 1):
                try:
                    return fn(*args, **kwargs)
                except BaseException:
                    if n == attempts:
                        raise
                    sleep(
                        compute_delay(
                            n, base=base, factor=factor,
                            max_delay=max_delay, jitter=jitter,
                        )
                    )
            raise AssertionError("unreachable")

        return wrapper  # type: ignore[return-value]

    return decorate
'''

# Attempt 2: the repair. Catches Exception, so KeyboardInterrupt propagates.
_DECORATOR_FIXED = _DECORATOR_BUGGY.replace(
    "                except BaseException:",
    "                except Exception:",
)

_TESTS = '''import pytest

from retrylib.backoff import compute_delay
from retrylib.decorator import retry


def test_backoff_grows_geometrically():
    assert compute_delay(1, jitter=False) == pytest.approx(0.1)
    assert compute_delay(2, jitter=False) == pytest.approx(0.2)
    assert compute_delay(3, jitter=False) == pytest.approx(0.4)


def test_backoff_clamps_at_max():
    assert compute_delay(50, jitter=False, max_delay=1.5) == pytest.approx(1.5)


def test_backoff_rejects_attempt_zero():
    with pytest.raises(ValueError):
        compute_delay(0)


def test_retry_succeeds_after_transient_failures():
    calls = []

    @retry(attempts=3, sleep=lambda _: None)
    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise RuntimeError("transient")
        return "ok"

    assert flaky() == "ok"
    assert len(calls) == 3


def test_retry_reraises_after_exhaustion():
    @retry(attempts=2, sleep=lambda _: None)
    def always_fails():
        raise RuntimeError("permanent")

    with pytest.raises(RuntimeError):
        always_fails()


def test_retry_does_not_swallow_keyboard_interrupt():
    """A retry helper must never make a process uninterruptible.

    With `except BaseException`, KeyboardInterrupt is caught and retried, so the
    body runs `attempts` times before the interrupt escapes. It must run once.
    """
    calls = []

    @retry(attempts=3, sleep=lambda _: None)
    def interrupted():
        calls.append(1)
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        interrupted()

    assert len(calls) == 1
'''


# unit id -> attempt number -> {relative path: content}
SPECIMENS: dict[str, dict[int, dict[str, str]]] = {
    "backoff": {
        1: {
            "retrylib/__init__.py": _INIT,
            "retrylib/backoff.py": _BACKOFF,
        },
    },
    "retry-decorator": {
        1: {"retrylib/decorator.py": _DECORATOR_BUGGY},
        2: {"retrylib/decorator.py": _DECORATOR_FIXED},
    },
    "tests": {
        1: {"tests/test_retrylib.py": _TESTS},
    },
}


def specimen_for(unit_id: str, attempt: int) -> dict[str, str]:
    """Recorded output for a unit at a given attempt.

    Falls back to the last recorded attempt so a repair on a unit that never
    had a planted defect replays its original (already correct) output.
    """
    by_attempt = SPECIMENS.get(unit_id)
    if not by_attempt:
        raise KeyError(f"no seeded specimen for unit {unit_id!r}")
    if attempt in by_attempt:
        return by_attempt[attempt]
    return by_attempt[max(by_attempt)]
