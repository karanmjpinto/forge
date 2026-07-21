"""Tests for the Calculator module (bugfix benchmark baseline).

These tests cover the working functions. The ``divide`` function has a
latent bug (no zero-division guard) that is NOT yet covered by a test.
The benchmark task asks the agent to fix the bug AND add a regression
test (``test_divide_by_zero_regression``) that would catch the original
bug if it ever regresses (VAL-BENCH-015). The pre-baked diff (and a
real agent run) makes the fix and adds the regression test.
"""

from __future__ import annotations

from calculator import add, divide, multiply, subtract


def test_add():
    assert add(2, 3) == 5


def test_subtract():
    assert subtract(5, 2) == 3


def test_multiply():
    assert multiply(3, 4) == 12


def test_divide():
    assert divide(10, 2) == 5.0
