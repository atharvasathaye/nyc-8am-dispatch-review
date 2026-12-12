# Power BI kit: late pickups

The repository does not include a `.pbix` file. It ships the tables, relationships, measures and
formatting rules needed to build one in Power BI Desktop in about 20 minutes.

```
python -m dispatch_review.reliability.powerbi_kit --results reports/results/reliability --out exports/powerbi-late
```

On Windows PowerShell, use the same command with a quoted path if it contains spaces, for
example `--out "C:\Users\me\Power BI\late"`. Then **Get data > Text/CSV** for each file.

## Tables

| Table | Grain | Keys |
|---|---|---|
| DimZone | TLC taxi zone | `zone_key` |
| DimWeek | Monday-start week | `week_key` |
| FactZoneWeekCell | week x zone x time band x provider | `week_key`, `zone_key` |
| FactZoneWeek | week x zone: shares, mix / within / residual, excess late rides | `week_key`, `zone_key` |
| FactReplayPick | week x capacity x method x rank: what each method picked and what happened next week | `week_key`, `zone_key` |
| FactReplayWeek | week x capacity x method: capture, precision, wasted reviews | `week_key` |

## Relationships

All many-to-one, single direction, dimension filters fact.

```mermaid
erDiagram
    DimZone ||--o{ FactZoneWeekCell : zone_key
    DimZone ||--o{ FactZoneWeek : zone_key
    DimZone ||--o{ FactReplayPick : zone_key
    DimWeek ||--o{ FactZoneWeekCell : week_key
    DimWeek ||--o{ FactZoneWeek : week_key
    DimWeek ||--o{ FactReplayPick : week_key
    DimWeek ||--o{ FactReplayWeek : week_key
```

## Measures (DAX)

Shares are always a ratio of sums, never an average of zone shares.

```dax
Rides = SUM ( FactZoneWeekCell[rides] )
Late rides = SUM ( FactZoneWeekCell[late_rides] )
Late share = DIVIDE ( [Late rides], [Rides] )

Raw change (pp) = SUMX ( FactZoneWeek, FactZoneWeek[raw_change] ) * 100   -- one zone selected
Mix part (pp) = SUMX ( FactZoneWeek, FactZoneWeek[mix] ) * 100
Within part (pp) = SUMX ( FactZoneWeek, FactZoneWeek[within] ) * 100

Excess late rides = SUM ( FactZoneWeek[excess_late] )

Capture at 5 =
VAR c = CALCULATE ( SUM ( FactReplayWeek[captured] ), FactReplayWeek[k] = 5 )
VAR o = CALCULATE ( SUM ( FactReplayWeek[oracle] ), FactReplayWeek[k] = 5 )
RETURN DIVIDE ( c, o )

Wasted reviews at 5 = CALCULATE ( SUM ( FactReplayWeek[wasted] ), FactReplayWeek[k] = 5 )
```

Filter `FactZoneWeek[suppressed] = FALSE` on every visual that shows a single zone's share,
so cells under 30 rides are never shown alone.

## Formatting

- Late share: percentage, one decimal. Point changes: a number with one decimal and the suffix " pp".
- One axis per chart. Show mix and within as two bars side by side, not on two axes.
- Color: one neutral gray for the baseline, one blue for this week; red only for "review".
- Titles say the decision, for example "Five zones to review this week", not "Top 5".
- Add alt text to each visual and keep a table view on the same page.
