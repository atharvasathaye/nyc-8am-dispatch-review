# PROGRESS (continuation file)

Working copy: /home/user/dispatch-review (git, main). Mirror: /mnt/project-files/dispatch-review (`scripts/mirror.sh`, no venv/raw data).
Restore a fresh session: `rsync -a /mnt/project-files/dispatch-review/ ~/dispatch-review/ && cd ~/dispatch-review && python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt -e .`
Dev synthetic warehouse (never report its numbers): `DR_WAREHOUSE=/home/user/devdata/warehouse/dispatch.duckdb`.

## Blockers
- Session network blocks the TLC CloudFront host, Open-Meteo and NOAA. PyPI + GitHub work.
- Creating a repo through `gh api user/repos` is refused for this integration. Asked Atharva (2026-12-11) to create the
  empty private repo `atharvasathaye/nyc-8am-dispatch-review`. No answer yet.
- Publishing (making the repo public, LinkedIn) waits for Atharva's yes.

## Done
- Sources verified and documented (docs/sources.md).
- Ingestion: retries, atomic writes, schema contract, manifest (SHA-256, rows, schema hash), ETag change detection, partial refresh keeps last good.
- dbt: staging -> intermediate (dedupe, DST fix, DQ flags, incremental zone-hour with wait histogram) -> marts -> reporting
  (baseline, mix vs performance, flags, priority score, drivers, actions).
- Pipeline orchestrator (refresh/build/export/restore); data-refresh.yml and ci.yml (untested until the repo exists).
- Analytics: detectors, expected-wait models, planted-problem evaluation, threshold sweep/FDR, sensitivity, scenarios, explore.
- Agent: 7 tools, SQL guard, verifier, offline planner, Claude manual loop; 58-case eval (58/58 offline on synthetic).
- Streamlit app (8 pages, smoke-tested), daily briefing, Power BI export + model doc with DAX, parity tests.
- Docs: README, methodology, sources, data dictionary (generated + coverage test), Power BI model, decisions, engineering log (13 entries).
- reports/results.md generator (report.py) with synthetic banner and 5x check vs noise floor and naive list.

## Next (once the repo exists)
1. add_repo(atharvasathaye/nyc-8am-dispatch-review, push) -> push main.
2. Ask Atharva / dispatch `data-refresh` (workflow_dispatch). Months in config/settings.yml run to 2026-10; later months may not be published yet (exit 3 = partial, still publishes).
3. Fetch data-snapshot -> `python -m dispatch_review.pipeline build --snapshot` -> explore, experiments, agent evals, report.
4. Screenshots of the app on real data; fill case study, LinkedIn post, portfolio blurb, resume bullets, interview talking points with real numbers only.
5. Clean-environment reproducibility check (fresh venv from requirements, CI green).

## Presentation drafts (private, outside the repo)
- /mnt/project-files/dispatch-review-presentation/: case study, LinkedIn post, portfolio blurb, resume entry (LaTeX),
  interview talking points. Placeholders [[...]] filled only from reports/results.md after the real-data run.
  No university research mention; never name the consulting client. Post/publish only on Atharva's yes.
- Counts that are true now: 80 pytest tests, 57 dbt tests, 21 dbt models, 58 agent eval cases, 13 engineering-log entries.
