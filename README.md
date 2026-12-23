# The 8 AM Dispatch Review

**Decision: hold.** On a year of NYC ride-hail trips, a mix-adjusted ranking of where to send five
weekly investigations did not beat a simple rule. Keep the simple rule (last week's extra late
rides, picked before the holdout was scored) and use the mix split to check each pick.

The question it answers: at 8 AM Monday, did the share of completed rides picked up more than
10 minutes after the request rise because comparable places and hours got worse, or because the
ride mix changed? And with only five investigations a week, where should they go? The 10 minute
line and the five-review limit are assumptions for this project, not any company's policy.

![The 8 AM Monday page on the real data: this week's five zones, each with its raw change split into ride mix and comparable hours](docs/screenshots/monday.png)

![Share of the best possible next-week extra late rides captured on the locked holdout](docs/figures/replay_holdout.png)

- **Result.** On the 12 locked holdout weeks the mix-adjusted ranking captured 0.91x what the
  strongest simple ranking captured (paired 90% interval 0.69x to 1.14x). Even perfect
  hindsight was only 1.47x the simple ranking, so the 5x stretch target was not reachable on this data.
- **Second round.** 14 rankings that forecast next week's extra late rides (smoothing, shrinkage,
  trend blends, and ridge and LightGBM models refitted weekly on earlier weeks only). The best on
  development weeks was 1.02x last week's excess there, but on the holdout it captured 0.79x the
  strongest simple ranking and 0.86x last week's excess. The decision stays hold.
- **Limitation.** Trip records cover completed trips only: no cancellations, driver supply or
  causes. The replay measures where extra late rides showed up next week, not what an
  investigation would have fixed.

## Try it

Offline, from a clean clone, no network (synthetic sample, about a minute):

```bash
python -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt -e .
python -m dispatch_review.cli demo --serve
```

```powershell
python -m venv .venv; .venv\Scripts\Activate.ps1; pip install -r requirements-dev.txt -e .
python -m dispatch_review.cli demo --serve
```

Real data end to end (network to the TLC host, about 6 GB of free disk per month; the published
results were built this way in GitHub Actions):

```bash
python -m dispatch_review.cli full
```

The same command works in PowerShell. Paths with spaces work in both (tested). To open the app
on the published real-data results without downloading anything:
`streamlit run app/streamlit_app.py` (it reads `reports/results/reliability`).

## Status

| Part | State | Evidence |
|---|---|---|
| Real data | 12 months, Nov 2025 to Oct 2026, 254,812,640 records, 251,609,908 included | [source ledger](docs/source_ledger.md), [report](reports/reliability.md) |
| Metric contract | Late = more than 600 s; 600 s is on time; one reason per excluded record | [metric contract](docs/metric_contract.md) |
| Mix split | Exact two-factor split; SQL and Python agree to 5.6e-17 | `tests/test_decomposition.py` |
| Challenge this alert | 1,831 alerts searched; 2 reversed, 24 shrank by half or more (exploratory) | [report](reports/reliability.md) |
| Weekly replay | 42 decision weeks, 12 locked; ceiling first | [report](reports/reliability.md) |
| App | Monday, challenge, replay with reveal, data trust, what-if, assistant review, brief | `tests/test_reliability_app.py` |
| Assistant | 53 versioned evals pass; 5 of 5 planted wrong numbers blocked | `evals/assistant_v1.json` |
| Fault fixtures | 10 planted data faults caught | [fault fixtures](docs/fault_fixtures.md) |
| Power BI | CSV kit, relationships, DAX; no .pbix | [kit](docs/powerbi-late-pickups.md) |
| Full rebuild from raw files | `cli full` on an empty disk downloaded all 12 months and matched the published results with 0 differences (Dec 14, 33 min on a GitHub runner) | `.github/workflows/full-run.yml` |
| Checks on every push | 269 tests, type check clean, coverage gate at 97% (98% now), lint | `.github/workflows/ci.yml` |
| Screenshots, print test of the brief | Every page opened in Chromium at desktop and phone width with no errors; the brief prints on one Letter page | [screenshots](#screenshots), `scripts/screenshots.py` |
| Claude-backed assistant | Tested with stub clients only; not scored with a real key | `tests/test_assistant.py` |

## Screenshots

Taken by `scripts/screenshots.py` in the `screenshots` workflow, on the published real-data results.

| | |
|---|---|
| ![Challenge this alert](docs/screenshots/challenge.png) **Challenge this alert.** Brooklyn Navy Yard rose 2.3 points, but held at the old ride mix it fell 0.5. | ![Replay](docs/screenshots/replay.png) **Replay.** Each Monday's five, then next week's outcome; the final 12 weeks were locked. |
| ![Data trust](docs/screenshots/trust.png) **Data trust.** Every raw record is either included or excluded for one reason, month by month. | ![Ask](docs/screenshots/ask-review.png) **Ask.** Answers come from fixed functions; every number is checked before it is shown. |
| ![Operations brief](docs/screenshots/brief.png) **Operations brief.** One page, also as a [PDF](docs/screenshots/ops-brief.pdf). | ![Phone](docs/screenshots/monday-phone.png) **Phone width.** |

## How it works

1. **Cohort.** Every completed trip is assigned to its pickup hour and zone. Each record gets one
   primary reason in a fixed order (duplicate, missing pickup, missing request, unknown zone,
   ambiguous clock-change hour, pickup before request, included), so the waterfall adds up.
2. **Split.** Each zone-week is compared with its 8 prior weeks, cell by cell (time band x
   provider). The change in late share splits exactly into ride mix, like-for-like change, and a
   residual for cells with no baseline. A coarser grouping and a baseline-weighted version are
   reported beside it.
3. **Challenge this alert.** With rules fixed in advance, every rise of 2+ points is tested: does it
   survive, shrink by half, or reverse once the mix is held constant? The number searched is shown.
4. **Replay.** Every past Monday, each method picks five zones using only data available then. The
   outcome is next week's extra late rides against rates frozen at decision time. Baselines:
   highest volume, highest late share, largest raw jump, last week's excess, a seeded random five,
   and the best of these frozen on development weeks. The final 12 weeks are a locked holdout.
5. **Decision.** A ranking replaces the simple rule only if the paired 90% interval of its weekly
   gain is above zero.

## Documentation

- [Late-pickup report](reports/reliability.md) and [one-page ops brief](reports/ops-brief.html)
- [Metric contract](docs/metric_contract.md), [requirements and traceability](docs/requirements.md), [claims ledger](docs/claims.md)
- [Source ledger](docs/source_ledger.md), [sources and terms](docs/sources.md), [fault fixtures](docs/fault_fixtures.md)
- [Decisions](docs/decisions.md), [engineering log](docs/engineering-log.md)
- [Power BI kit](docs/powerbi-late-pickups.md), [walkthrough script](docs/walkthrough.md), [sample issue](docs/sample_issue.md)

---

## Earlier version: the daily wait review

The project started as a daily review of mean waits by zone and daypart. That pipeline, its app
pages and its evaluation still run; their write-up is in [docs/daily-wait-review.md](docs/daily-wait-review.md).

## Licence

Code: [MIT](LICENSE). Data: see [docs/sources.md](docs/sources.md) for each source's terms.
