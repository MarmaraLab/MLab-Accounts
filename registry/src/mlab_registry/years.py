"""School years, named by their first calendar year: 2026-27 is 2026."""

from __future__ import annotations

from datetime import date


def current_school_year(today: date | None = None) -> int:
    """School years start in July or later."""
    today = today or date.today()
    return today.year if today.month >= 7 else today.year - 1
