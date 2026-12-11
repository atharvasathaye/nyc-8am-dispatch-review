# PROGRESS (continuation file)

Working copy: /home/user/dispatch-review (git). Mirror: /mnt/project-files/dispatch-review (rsync, no venv/raw data).
Restore a fresh session: `rsync -a /mnt/project-files/dispatch-review/ ~/dispatch-review/ && cd ~/dispatch-review && python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt -e .`

## Blockers
- Session network blocks d37ci6vzurychx.cloudfront.net (TLC) and archive-api.open-meteo.com. PyPI + GitHub work.
- `gh api user/repos` (create repo) is refused for this integration. Asked Atharva (2026-12-11 23:05Z) to create
  private repo `atharvasathaye/nyc-8am-dispatch-review`. Then: add_repo(push) -> push -> run data-refresh workflow
  -> fetch `data-snapshot` branch -> `python -m dispatch_review.pipeline build --snapshot`.

## Done
- Sources verified (TLC page + dictionary 2025-03-18, Open-Meteo terms CC BY 4.0 non-commercial, NOAA GHCN-D, python-holidays).
- Ingestion (retries, atomic writes, schema contract, manifest, ETag change detection, refresh-failure keeps last good).
- dbt: staging -> int_trips__validated (dedupe, DST correction, DQ flags) -> incremental zone-hour aggregates with
  wait histogram -> marts (dims, fct_zone_hour, fct_zone_daypart_daily) -> reporting (baseline, shift-share
  decomposition, flags, priority score, drivers, actions). 82 tests pass on synthetic fixture.
- Pipeline orchestrator (refresh/build/export/restore) tested on fixture incl. snapshot mode.
- data-refresh.yml workflow written (untested until repo exists).

## Findings to carry forward (fixture only, not results)
- z>=2 flag threshold yields false positives on pure-noise synthetic cells -> needs multiple-testing control;
  evaluate on real data with injected anomalies.

## Next
- ci.yml, pytest suite (incl. controlled-failure tests), modeling (baselines vs ML, chronological CV, injection
  eval), scenario analysis, Streamlit app, agent + 40+ evals, briefing, docs.
