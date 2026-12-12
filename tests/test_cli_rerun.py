"""The CLI's offline pieces and the month-rerun comparison."""
import duckdb

from dispatch_review import cli
from dispatch_review.reliability.rerun import compare


def test_rerun_compare_identical_and_changed(reliability_fixture):
    f = (reliability_fixture["snapshot"] / "pickup_cohort" / "2026-03.parquet").as_posix()
    con = duckdb.connect()
    try:
        same = compare(f"select * from read_parquet('{f}')", f"select * from read_parquet('{f}')", con)
        assert same["identical"] and same["only_fresh"] == same["only_published"] == 0
        changed = compare(f"select * replace (n_late + (pu_location_id = 79)::int as n_late) from read_parquet('{f}')",
                          f"select * from read_parquet('{f}')", con)
        assert not changed["identical"] and changed["max_abs_diff_n_late"] == 1
        dropped = compare(f"select * from read_parquet('{f}') where pu_location_id <> 79",
                          f"select * from read_parquet('{f}')", con)
        assert dropped["only_published"] > 0 and not dropped["identical"]
    finally:
        con.close()


def test_report_command_writes_both_files(reliability_fixture, tmp_path):
    out = tmp_path / "a folder with spaces"
    assert cli.main(["report", "--results", str(reliability_fixture["out"]), "--out", str(out)]) == 0
    md = (out / "reliability.md").read_text()
    html = (out / "ops-brief.html").read_text()
    assert "## Replay" in md and "hypothetical" in md
    assert html.startswith("<!doctype html>") and "@page" in html


def test_replay_command_accepts_paths_with_spaces(reliability_fixture, tmp_path):
    out = tmp_path / "replay out"
    assert cli.main(["replay", "--snapshot", str(reliability_fixture["snapshot"]), "--out", str(out)]) == 0
    assert (out / "reliability.json").exists()
