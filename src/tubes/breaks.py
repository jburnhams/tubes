"""How long to play between breaks on a given day: the base `break_minutes`, or a schedule of (date, minutes) entries.

The schedule is the setting `break_schedule`, text of `YYYY-MM-DD=minutes` entries joined by commas (settings hold strings, and a short list
needs no table). `normalise` keeps it canonical: sorted by date, one entry a day (a later entry for the same day overrides an earlier one, so
saving "add this day" over an existing day replaces it). Between two entries the minutes change in a straight line by day; before the first
entry and after the last the nearest entry's value holds; with no entries the base is used. The web form mirrors this in
`web/src/screens/SettingsScreen.tsx` for its list, but only the server computes the effective value (`GET /api/break`), so the player never
needs the schedule."""

import datetime as dt
import itertools

MIN_MINUTES, MAX_MINUTES = 1.0, 1440.0


def parse(text: str) -> dict[dt.date, float]:
    """The entries of a schedule, by date; ValueError names the first entry that is not `YYYY-MM-DD=minutes` within range."""
    found: dict[dt.date, float] = {}
    for raw in text.split(","):
        item = raw.strip()
        if not item:
            continue
        day, sep, minutes = item.partition("=")
        try:
            if not sep:
                raise ValueError
            when = dt.date.fromisoformat(day.strip())
            value = float(minutes)
        except ValueError:
            raise ValueError(f"{item!r} is not a date and minutes, as 2026-12-31=15") from None
        if not MIN_MINUTES <= value <= MAX_MINUTES:  # also false for nan
            raise ValueError(f"{item!r}: minutes must be from {MIN_MINUTES:g} to {MAX_MINUTES:g}")
        found[when] = value  # a later entry for a day overrides
    return found


def _num(v: float) -> str:
    return f"{v:g}"


def normalise(text: str) -> str:
    """Settings normaliser: the canonical text of a schedule (sorted by date, one entry a day)."""
    return ",".join(f"{d.isoformat()}={_num(m)}" for d, m in sorted(parse(text).items()))


def effective(base: float, schedule: str, today: dt.date) -> float:
    """The minutes between breaks on `today`: interpolated by day between the entries around it, the nearest entry's value outside
    them, `base` when there are none."""
    entries = sorted(parse(schedule).items())
    if not entries:
        return base
    if today <= entries[0][0]:
        return entries[0][1]
    if today >= entries[-1][0]:
        return entries[-1][1]
    for (d0, m0), (d1, m1) in itertools.pairwise(entries):
        if d0 <= today <= d1:
            return m0 + (m1 - m0) * (today - d0).days / (d1 - d0).days
    return base  # unreachable: the entries cover every day between the first and the last
