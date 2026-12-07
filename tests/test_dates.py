"""Offline unit tests for CK3 date arithmetic."""

from __future__ import annotations

import pytest

from puppetking import dates


def test_in_game_measured_intervals():
    # Measured in CK3 1.21.1.1: tick_day 30 from 1066.9.15 -> 1066.10.15,
    # then tick_day 78 -> 1067.1.1.
    assert dates.days_between("1066.9.15", "1066.10.15") == 30
    assert dates.days_between("1066.10.15", "1067.1.1") == 78


def test_round_trip_and_errors():
    for value in ("1066.9.15", "1067.1.1", "1067.12.31", "1100.3.1"):
        assert dates.from_days(dates.to_days(value)) == value
    assert dates.add_days("1067.1.2", 59) == "1067.3.2"
    with pytest.raises(ValueError):
        dates.parse("1067.2.30")
    with pytest.raises(ValueError):
        dates.parse("1067-1-1")
