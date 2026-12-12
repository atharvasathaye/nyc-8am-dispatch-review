"""The metric contract in code. docs/metric_contract.md is the prose version; a test checks
that the two agree on every number.

Hypothetical operating rules (not any company's policy): a pickup is late when the wait from
request to pickup is over ten minutes, and operations can assign five investigations a week."""
from __future__ import annotations

from datetime import date

LATE_THRESHOLD_S = 600          # wait_s > 600 is late; exactly 600 s is on time
REVIEWS_PER_WEEK = 5            # the Monday capacity; replay also reports 3 and 10
CAPACITIES = (3, 5, 10)

# Baselines
DAILY_BASELINE_DAYS = 8         # 8 preceding same weekdays (yesterday vs the 8 Sundays before it)
WEEKLY_BASELINE_WEEKS = 8       # last complete Monday-Sunday week vs the 8 weeks before it

# Support rules for ranking a zone in a week (current rides, baseline rides)
SUPPORT = (200, 800)
SUPPORT_ALTERNATIVES = ((100, 400), (500, 2000))
SUPPRESS_BELOW = 30             # no rate is displayed for a cell with fewer rides

# Sensitivity exclusions (rides are never silently dropped; these are reported alongside)
LONG_WAIT_SENSITIVITY_MIN = (60, 120)

# Time bands: daypart x weekday/weekend. The decomposition cells are zone x band x provider
# (city level) or band x provider (inside one zone).
DAYPARTS = {
    "overnight": range(0, 6), "am_peak": range(6, 10), "midday": range(10, 16),
    "pm_peak": range(16, 20), "evening": range(20, 24),
}

# Replay
HOLDOUT_WEEKS = 12              # the final 12 evaluable weeks are locked until the method is frozen
RANDOM_SEED = 20251103
MATERIAL_EXCESS_RIDES = 25      # a pick is "right" when next week's excess late rides reach this
MATERIAL_EFFECT_PP = 1.0        # ... and the zone's late share is at least 1 point above reference

# Clock changes in the data window (America/New_York). On these dates the 01:00-03:59 pickup
# hours are reported with and without (spring: 02:00 does not exist; fall: 01:00 happens twice).
DST_DATES = (date(2025, 11, 2), date(2026, 3, 8), date(2026, 11, 1))
DST_AFFECTED_HOURS = (1, 2, 3)

PROVIDERS = {"HV0002": "Juno", "HV0003": "Uber", "HV0004": "Via", "HV0005": "Lyft"}


def daypart(hour: int) -> str:
    for name, hours in DAYPARTS.items():
        if hour in hours:
            return name
    raise ValueError(hour)


def time_band(hour: int, weekday: int) -> str:
    """weekday: Monday = 0."""
    return f"{'weekend' if weekday >= 5 else 'weekday'}_{daypart(hour)}"


TIME_BAND_SQL = """
    (case when isodow(pickup_hour) >= 6 then 'weekend_' else 'weekday_' end) ||
    (case when hour(pickup_hour) < 6 then 'overnight'
          when hour(pickup_hour) < 10 then 'am_peak'
          when hour(pickup_hour) < 16 then 'midday'
          when hour(pickup_hour) < 20 then 'pm_peak'
          else 'evening' end)"""
