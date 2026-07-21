"""Calculator module with a deliberate bug (bugfix benchmark baseline).

The ``divide`` function below does NOT guard against zero division.
The benchmark task asks the agent to:

1. Fix the bug so ``divide(x, 0)`` raises a clear ``ZeroDivisionError``
   (or returns a documented sentinel) instead of crashing the Python
   interpreter with an unhandled exception path that leaks state.
2. Add a regression test that would catch the original bug if it ever
   regresses (VAL-BENCH-015).

The pre-baked diff (and a real agent run) makes the fix and adds the
regression test.
"""

from __future__ import annotations


def add(a: float, b: float) -> float:
    return a + b


def subtract(a: float, b: float) -> float:
    return a - b


def multiply(a: float, b: float) -> float:
    return a * b


def divide(a: float, b: float) -> float:
    # BUG: no zero-division guard. The caller gets an unhandled
    # ZeroDivisionError with no context, and downstream state can
    # be left inconsistent. The fix should raise a clear, documented
    # ZeroDivisionError with a helpful message.
    return a / b
