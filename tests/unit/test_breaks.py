import datetime as dt

import pytest

from tubes import breaks

D = dt.date


def test_no_entries_uses_the_base():
    assert breaks.effective(20, "", D(2026, 12, 10)) == 20


def test_before_first_and_after_last_hold_the_nearest_value():
    s = "2026-12-10=30,2026-12-20=10"
    assert breaks.effective(20, s, D(2026, 1, 1)) == 30
    assert breaks.effective(20, s, D(2026, 12, 10)) == 30
    assert breaks.effective(20, s, D(2026, 12, 20)) == 10
    assert breaks.effective(20, s, D(2030, 1, 1)) == 10


def test_between_entries_is_a_straight_line_by_day():
    s = "2026-12-10=30,2026-12-20=10,2026-12-30=20"
    assert breaks.effective(5, s, D(2026, 12, 15)) == 20
    assert breaks.effective(5, s, D(2026, 12, 12)) == pytest.approx(26)
    assert breaks.effective(5, s, D(2026, 12, 25)) == 15


def test_single_entry_is_fixed_everywhere():
    assert breaks.effective(20, "2026-12-10=12", D(2025, 1, 1)) == 12
    assert breaks.effective(20, "2026-12-10=12", D(2027, 1, 1)) == 12


def test_normalise_sorts_and_keeps_one_a_day_the_last_winning():
    assert breaks.normalise("2026-12-20=10, 2026-12-10=30.5,2026-12-20=12") == "2026-12-10=30.5,2026-12-20=12"
    assert breaks.normalise("") == ""


@pytest.mark.parametrize(
    "text",
    ["2026-12-10", "tomorrow=5", "2026-13-01=5", "2026-12-10=0", "2026-12-10=1441", "2026-12-10=x", "2026-12-10=nan"],
)
def test_normalise_refuses_bad_entries(text):
    with pytest.raises(ValueError, match=r"date and minutes|minutes must be"):
        breaks.normalise(text)
