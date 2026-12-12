# PROGRESS (continuation file)

Working copy: /home/user/dispatch-review (git, main). Mirror: /mnt/project-files/dispatch-review (`scripts/mirror.sh`, no venv/raw data).
Repository: github.com/atharvasathaye/nyc-8am-dispatch-review (private). Real-data aggregates: branch `data-snapshot`.
Restore a fresh session: clone the repo, then follow the README quickstart (`git worktree add data/snapshot origin/data-snapshot`).
Dev synthetic warehouse (never report its numbers): `DR_WAREHOUSE=/home/user/devdata/warehouse/dispatch.duckdb`.

## Blockers
- No browser in the build environment, so the README has static charts (scripts/figures.py) and no app screenshots.
- Publishing (making the repo public, LinkedIn) waits for Atharva's yes.

## Done
- Sources verified and documented (docs/sources.md).
- Ingestion: retries, atomic writes, schema contract, manifest (SHA-256, rows, schema hash), ETag change detection, partial refresh keeps last good.
- dbt: staging -> intermediate -> marts -> reporting; analysis window fixed to the loaded months (coverage_bounds macro).
- GitHub Actions: ci.yml green; data-refresh.yml downloaded and aggregated Nov 2025 to Oct 2026 (254.8M trips) into data-snapshot.
- Real-data run: explore, experiments, agent evals (58/58 offline), report -> reports/results.md, README charts. Fresh-clone reproducibility check matches (README).
- 5x target not met: production recall@5 36.4% vs 19.5% highest wait; rider-minutes 2.2x; best wait model 1.22x (ceiling ~5.6x).
- Agent: 7 tools, SQL guard, verifier, offline planner, Claude manual loop (Claude path not scored).
- Streamlit app (8 pages, smoke-tested), daily briefing, Power BI export + model doc with DAX, parity tests.
- Docs: README with real findings, methodology section 13, data dictionary from the real warehouse, engineering log (22 entries).
- Presentation drafts filled from reports/results.md (see below).

## Counts that are true now
82 pytest tests, 58 dbt tests, 21 dbt models, 58 agent eval cases, 22 engineering-log entries.

## Presentation drafts (private, outside the repo)
- /mnt/project-files/dispatch-review-presentation/: case study, LinkedIn post, portfolio blurb, resume entry (LaTeX),
  interview talking points. No university research mention; never name the consulting client. Post/publish only on Atharva's yes.
