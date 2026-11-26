"""
tests/core/test_command_errors.py — Tests for apps.core.command_errors (SNOW-1425).

``ReportedCommandError`` must stay a ``CommandError`` in every respect a
caller relies on: ``except CommandError`` catches it, and it keeps the
non-zero ``returncode`` Django exits with, which is its own code,
``REPORTED_RETURNCODE``, so a scheduled child's exit tells it apart
(SNOW-1565).
"""

from __future__ import annotations

import pytest
from django.core.management.base import CommandError

from apps.core.command_errors import REPORTED_RETURNCODE, ReportedCommandError


class TestReportedCommandError:
    """``ReportedCommandError`` behaves as a ``CommandError``."""

    def test_is_caught_as_a_command_error(self) -> None:
        """A plain ``except CommandError`` still catches it."""
        with pytest.raises(CommandError, match="already reported"):
            raise ReportedCommandError("already reported")

    def test_exits_with_its_own_returncode(self) -> None:
        """It exits 3, not a plain CommandError's 1, and honours an explicit code."""
        assert REPORTED_RETURNCODE == 3
        assert ReportedCommandError("x").returncode == 3
        assert CommandError("x").returncode == 1
        assert ReportedCommandError("x", returncode=4).returncode == 4
