"""Validate and run read-only SQL for the analytics agent.

Three layers, so one mistake does not open the warehouse:
1. Parse with sqlglot (DuckDB dialect): exactly one statement, and it must be a query.
2. Walk the tree: only allow-listed reporting tables (schema-qualified) or CTEs defined in the
   query; no table functions, file paths or functions that reach outside the database.
3. Run on a read-only DuckDB connection with external access disabled, a row cap and a timeout.
"""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass

import duckdb
import sqlglot
from sqlglot import exp

# Aggregated, analysis-ready tables only. Trip-level staging/intermediate models stay out of reach.
ALLOWED_TABLES = {
    "marts.dim_zone", "marts.dim_date", "marts.dim_hour", "marts.dim_company",
    "marts.fct_zone_hour", "marts.fct_zone_daypart_daily", "marts.fct_weather_hourly",
    "reporting.rpt_city_daily", "reporting.rpt_daily_priorities",
    "reporting.rpt_zone_daypart_problems", "reporting.rpt_weather_crosscheck",
}

_DENY_FUNC = re.compile(
    r"^(read_|parquet_|csv_|json_|sniff_|glob$|getenv$|current_setting$|query$|query_table$|"
    r"load$|install$|http|s3|duckdb_|pragma_|which_secret$|set_|system$|shell$|iceberg|delta_|sqlite_|postgres_|mysql_)",
    re.IGNORECASE,
)
_DENY_NODES = (
    exp.Insert, exp.Update, exp.Delete, exp.Create, exp.Drop, exp.Alter, exp.Command,
    exp.Copy, exp.Pragma, exp.Attach, exp.Detach, exp.Set, exp.Use, exp.Merge,
)

MAX_ROWS = 200
TIMEOUT_S = 10.0


class SqlRejected(ValueError):
    """The query failed validation; the message says why in plain words."""


@dataclass
class ValidatedSql:
    original: str
    executed: str
    tables: list[str]


def validate(sql: str, max_rows: int = MAX_ROWS) -> ValidatedSql:
    if not sql or not sql.strip():
        raise SqlRejected("empty query")
    try:
        statements = [s for s in sqlglot.parse(sql, read="duckdb") if s is not None]
    except sqlglot.errors.ParseError as e:
        raise SqlRejected(f"could not parse the query: {str(e).splitlines()[0]}") from None
    if len(statements) != 1:
        raise SqlRejected("only one statement is allowed")
    tree = statements[0]
    if not isinstance(tree, exp.Query):
        raise SqlRejected(f"only SELECT queries are allowed, got {type(tree).__name__.upper()}")
    for node in tree.walk():
        if isinstance(node, _DENY_NODES):
            raise SqlRejected(f"{type(node).__name__.upper()} is not allowed")
        if type(node).__name__.startswith("Read"):
            raise SqlRejected("reading files is not allowed")
        if isinstance(node, exp.Anonymous) and _DENY_FUNC.match(str(node.this)):
            raise SqlRejected(f"function {node.this} is not allowed")
        if isinstance(node, exp.Func) and _DENY_FUNC.match(node.sql_name() or ""):
            raise SqlRejected(f"function {node.sql_name()} is not allowed")

    cte_names = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    used = []
    for t in tree.find_all(exp.Table):
        if not isinstance(t.this, exp.Identifier):
            raise SqlRejected(f"table functions are not allowed: {t.sql(dialect='duckdb')}")
        name = t.name.lower()
        db = (t.db or "").lower()
        if t.catalog:
            raise SqlRejected("catalog-qualified names are not allowed")
        if not db:
            if name in cte_names:
                continue
            raise SqlRejected(f"unknown table '{t.name}': use a schema-qualified table, e.g. reporting.rpt_daily_priorities")
        full = f"{db}.{name}"
        if full not in ALLOWED_TABLES:
            raise SqlRejected(f"table {full} is not available to the agent")
        used.append(full)
    if not used:
        raise SqlRejected("the query must read at least one reporting table")
    inner = tree.sql(dialect="duckdb")
    return ValidatedSql(sql, f"select * from ({inner}) as agent_q limit {int(max_rows)}", sorted(set(used)))


def agent_connection(path: str) -> duckdb.DuckDBPyConnection:
    """Read-only connection with file and network access switched off and the settings locked.

    DuckDB shares one database instance per file within a process, so a second connection to the
    same warehouse (the app opens several) finds the settings already locked; that is fine as
    long as external access is still off, which is checked rather than assumed."""
    con = duckdb.connect(path, read_only=True, config={"enable_external_access": "false"})
    try:
        con.execute("set lock_configuration = true")
    except duckdb.InvalidInputException:
        pass
    setting = con.execute("select current_setting('enable_external_access')").fetchone()
    if setting is None or setting[0] is not False:
        raise RuntimeError("external access is enabled on the agent's warehouse connection")
    return con


def run(con: duckdb.DuckDBPyConnection, sql: str, max_rows: int = MAX_ROWS,
        timeout_s: float = TIMEOUT_S) -> tuple[ValidatedSql, list[dict]]:
    v = validate(sql, max_rows)
    timer = threading.Timer(timeout_s, con.interrupt)
    timer.start()
    try:
        cur = con.execute(v.executed)
        cols = [d[0] for d in cur.description or []]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    except duckdb.InterruptException:
        raise SqlRejected(f"query ran longer than {timeout_s:g} seconds") from None
    except duckdb.Error as e:
        raise SqlRejected(f"query failed: {str(e).splitlines()[0]}") from None
    finally:
        timer.cancel()
    return v, rows
