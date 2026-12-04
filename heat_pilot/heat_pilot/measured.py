"""What Heat Pilot really saves, measured on the heat meter - not the rule of thumb (6 % per degree lower).

The meter's energy each day is compared with the outdoor temperature: before Heat Pilot controlled the house, how
much heat a day took per degree of cold (heating degree days, a straight line through the days), and after it, what
that line says the same weather would have taken against what the meter really used. Hot water is in both (the
line's base), so it doesn't count as saved.

Only from Home Assistant's own long-term statistics (the meter's and an outdoor sensor's), and only with enough
days on both sides: 10 cold days before, 7 after. Else nothing is shown.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

BASE_C = 17.0      # heating degree days below this outdoor temperature
COLD_DD = 3.0      # a day counts when it needed at least this many degree days of heat
MIN_BEFORE, MIN_AFTER = 10, 7
BEFORE_DAYS = 60


def degree_days(mean_c: float) -> float:
    return max(0.0, BASE_C - mean_c)


def fit(days: list[tuple[float, float]]) -> tuple[float, float] | None:
    """energy = a + b * degree days, by least squares - None when it doesn't make a heating line (b <= 0)."""
    n = len(days)
    if n < 2:
        return None
    mx, my = sum(x for x, _ in days) / n, sum(y for _, y in days) / n
    sxx = sum((x - mx) ** 2 for x, _ in days)
    if sxx <= 0:
        return None
    b = sum((x - mx) * (y - my) for x, y in days) / sxx
    a = my - b * mx
    return (a, b) if b > 0 else None


def savings(energy: dict[date, float], outdoor: dict[date, float], since: date, today: date) -> dict[str, Any] | None:
    """Saved share (%) after `since`, from daily energy and daily mean outdoor temperature."""
    before = [(degree_days(outdoor[d]), energy[d]) for d in sorted(energy)
              if d < since and d in outdoor and degree_days(outdoor[d]) >= COLD_DD and energy[d] > 0]
    after = [(degree_days(outdoor[d]), energy[d]) for d in sorted(energy)
             if since < d < today and d in outdoor and degree_days(outdoor[d]) >= COLD_DD and energy[d] > 0]
    if len(before) < MIN_BEFORE or len(after) < MIN_AFTER:
        return None
    line = fit(before)
    if not line:
        return None
    a, b = line
    expected = sum(max(0.0, a + b * x) for x, _ in after)
    used = sum(y for _, y in after)
    if expected <= 0:
        return None
    pct = 100 * (1 - used / expected)
    if not -60 < pct < 60:
        return None  # a meter that was replaced, a long holiday … not a saving to show
    # How sure: the days before scatter around their line (weekends, guests, wind) - and the line itself is only as
    # good as the days it was drawn from. 95 % of the time the true saving lies within ± this.
    n = len(before)
    mx = sum(x for x, _ in before) / n
    sxx = sum((x - mx) ** 2 for x, _ in before)
    sd = (sum((y - (a + b * x)) ** 2 for x, y in before) / max(1, n - 2)) ** 0.5
    xs = [x for x, _ in after]
    var_days = sd ** 2 * len(xs)                                                  # each day's own scatter
    var_line = sd ** 2 * (len(xs) ** 2 / n + (sum(xs) - len(xs) * mx) ** 2 / sxx)  # the line drawn from few days
    df = max(1, n - 2)  # few days before: the scatter itself is only roughly known - a wider margin (Student's t)
    t95 = {1: 12.7, 2: 4.3, 3: 3.18, 4: 2.78, 5: 2.57, 6: 2.45, 7: 2.36, 8: 2.31, 9: 2.26, 10: 2.23, 12: 2.18, 15: 2.13,
           20: 2.09, 30: 2.04}
    mult = next((v for k, v in sorted(t95.items()) if df <= k), 1.96)
    pm = 100 * mult * (var_days + var_line) ** 0.5 / expected
    return {"pct": round(pct, 1), "pm": round(pm, 1), "sure": abs(pct) > pm, "before": len(before), "after": len(after),
            "since": since.isoformat()}


def _day(v: Any, tz) -> date | None:
    try:
        if isinstance(v, (int, float)):
            return datetime.fromtimestamp(v / 1000, tz).date()
        return datetime.fromisoformat(str(v)).astimezone(tz).date()
    except (TypeError, ValueError, OSError):
        return None


async def measure(ha: Any, energy_id: str, outdoor_id: str, since: date, tz, fahrenheit: bool = False) -> dict[str, Any] | None:
    """Reads both statistics a day at a time from Home Assistant and works out the saving."""
    today = datetime.now(tz).date()
    start = datetime.combine(since - timedelta(days=BEFORE_DAYS), datetime.min.time(), tz)
    res = await ha.command({"type": "recorder/statistics_during_period", "start_time": start.isoformat(),
                            "end_time": datetime.combine(today, datetime.min.time(), tz).isoformat(),
                            "statistic_ids": [energy_id, outdoor_id], "period": "day", "types": ["change", "mean"]})
    energy = {d: float(r["change"]) for r in (res or {}).get(energy_id) or []
              if r.get("change") is not None and (d := _day(r.get("start"), tz))}
    outdoor = {d: (float(r["mean"]) - 32) * 5 / 9 if fahrenheit else float(r["mean"]) for r in (res or {}).get(outdoor_id) or []
               if r.get("mean") is not None and (d := _day(r.get("start"), tz))}
    return savings(energy, outdoor, since, today)
