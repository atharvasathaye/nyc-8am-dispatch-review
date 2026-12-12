# Power BI reporting model

`python -m dispatch_review.powerbi --out exports/powerbi` writes a star schema as Parquet
files (plus `manifest.json` with row counts and columns). Load them in Power BI Desktop with
**Get data > Parquet** (one file per table) or **Folder** on `exports/powerbi`.

The export is tested (`tests/test_powerbi.py`): a weighted mean computed from the exported
sums reproduces the warehouse's citywide figures exactly, both fact tables carry the same
demand, every fact key resolves to a dimension row, and every dimension key is unique.

## Tables

| Table | Grain | Key columns |
|---|---|---|
| DimDate | one row per calendar day | `date_key` |
| DimZone | one row per TLC taxi zone | `zone_key` (TLC LocationID) |
| DimDaypart | one row per daypart (5) | `daypart_key`, `daypart_order` |
| DimHour | one row per hour of day | `hour_key`, `daypart_key` |
| DimCompany | one row per HVFHS licence | `company_key` (HV0003 Uber, HV0005 Lyft, ...) |
| FactZoneDaypartDaily | zone x daypart x day | `date_key`, `zone_key`, `daypart_key` |
| FactZoneHour | zone x hour x company x WAV flag | `date_key`, `hour_key`, `zone_key`, `company_key` |
| FactDailyPriorities | every flagged problem per review date, ranked (the 8 AM list is rank 1-5) | `date_key`, `zone_key`, `daypart_key`, `priority_rank` |
| FactWeatherHourly | one row per local hour | `date_key`, `hour_key` |

## Relationships

All single direction, many-to-one, dimension filters fact.

| From (many) | To (one) |
|---|---|
| FactZoneDaypartDaily[date_key] | DimDate[date_key] |
| FactZoneDaypartDaily[zone_key] | DimZone[zone_key] |
| FactZoneDaypartDaily[daypart_key] | DimDaypart[daypart_key] |
| FactZoneHour[date_key] | DimDate[date_key] |
| FactZoneHour[zone_key] | DimZone[zone_key] |
| FactZoneHour[hour_key] | DimHour[hour_key] |
| FactZoneHour[company_key] | DimCompany[company_key] |
| DimHour[daypart_key] | DimDaypart[daypart_key] (snowflake, lets daypart slice hourly facts) |
| FactDailyPriorities[date_key] | DimDate[date_key] |
| FactDailyPriorities[zone_key] | DimZone[zone_key] |
| FactDailyPriorities[daypart_key] | DimDaypart[daypart_key] |
| FactWeatherHourly[date_key] | DimDate[date_key] |

Mark `DimDate` as the date table. Sort `DimDaypart[daypart_key]` by `daypart_order` and
`DimDate[day_name]` by `day_of_week`.

## Measures

Ratios are always rebuilt from the additive columns, never averaged from the row-level
ratio columns (`wait_mean_min` and friends are there for row-level display only). That is
what keeps a borough or week total correct.

```DAX
Requests = SUM ( FactZoneDaypartDaily[n_requests] )

Mean wait (min) =
DIVIDE ( SUM ( FactZoneDaypartDaily[sum_wait_s] ), SUM ( FactZoneDaypartDaily[n_valid_wait] ) ) / 60

Long-wait share =
DIVIDE ( SUM ( FactZoneDaypartDaily[n_long_wait] ), SUM ( FactZoneDaypartDaily[n_valid_wait] ) )

Expected wait (min) =
DIVIDE ( SUM ( FactZoneDaypartDaily[expected_wait_min_x_trips] ), SUM ( FactZoneDaypartDaily[n_valid_wait_with_baseline] ) )

Excess wait (min) =
DIVIDE ( SUM ( FactZoneDaypartDaily[sum_wait_s_with_baseline] ), SUM ( FactZoneDaypartDaily[n_valid_wait_with_baseline] ) ) / 60
    - [Expected wait (min)]

Mix effect (min) =
DIVIDE ( SUM ( FactZoneDaypartDaily[mix_effect_rider_min] ), SUM ( FactZoneDaypartDaily[n_valid_wait_with_mix] ) )

Performance effect (min) =
DIVIDE ( SUM ( FactZoneDaypartDaily[performance_effect_rider_min] ), SUM ( FactZoneDaypartDaily[n_valid_wait_with_mix] ) )

Excess rider-minutes = SUM ( FactZoneDaypartDaily[excess_rider_minutes] )

Flagged problems =
CALCULATE ( COUNTROWS ( FactZoneDaypartDaily ), FactZoneDaypartDaily[is_flagged] = TRUE () )

Dispatch time (min) =
DIVIDE ( SUM ( FactZoneDaypartDaily[sum_dispatch_s] ), SUM ( FactZoneDaypartDaily[n_on_scene] ) ) / 60

Excluded share =
DIVIDE ( SUM ( FactZoneDaypartDaily[n_excluded_wait] ), SUM ( FactZoneDaypartDaily[n_requests] ) )

Uber share =
DIVIDE ( SUM ( FactZoneDaypartDaily[n_requests_uber] ), SUM ( FactZoneDaypartDaily[n_requests] ) )

Mean wait same weekday, 4 wks back (min) =
VAR d = MAX ( DimDate[date_key] )
RETURN
    CALCULATE (
        [Mean wait (min)],
        REMOVEFILTERS ( DimDate ),
        DimDate[date_key] IN { d - 7, d - 14, d - 21, d - 28 }
    )

Wait change vs same weekday (min) = [Mean wait (min)] - [Mean wait same weekday, 4 wks back (min)]
```

Notes:

- Cells with no baseline (a zone and daypart with no trips in the 4 prior same weekdays)
  drop out of Expected wait and Excess wait through `n_valid_wait_with_baseline`. Cells with
  a baseline but no mix expectation drop out of the two effects through
  `n_valid_wait_with_mix`, so over a selection Mix + Performance equals Excess only when the
  two denominators match. docs/methodology.md explains the decomposition.
- `Expected wait` uses each cell's own 4-week, same-weekday baseline, so it is not the same
  thing as the trailing same-weekday measure above, which looks back from the selected day.
- The priority score is computed in dbt and exported as is (`FactDailyPriorities`); a report
  should display it, not recompute it, so the dashboard, briefing, agent and report agree.

## Suggested pages

1. **Executive overview:** cards for Requests, Mean wait, Wait change vs same weekday and
   Flagged problems; a line of Mean wait by date; the FactDailyPriorities table filtered to
   the latest review date.
2. **Priorities:** stacked bar of the four score components by priority rank.
3. **Root cause:** a waterfall of Expected wait, Mix effect, Performance effect and Mean wait
   for a selected zone and daypart.
4. **Geography:** a filled map or bubble map on DimZone[lat]/[lon] with Excess wait.
5. **Trends:** matrix of DimDate[day_name] by DimHour[hour_key] with Mean wait from
   FactZoneHour (define the hourly versions of the measures on FactZoneHour's columns).
