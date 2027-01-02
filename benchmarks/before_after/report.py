"""Writes the report from saved results: ``python -m benchmarks.before_after.report``.

``--compare FOLDER`` also lists the attacks whose outcome is not the one saved in ``FOLDER``.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

from benchmarks.before_after.attacks import GOALS

ROOT = Path(__file__).parents[2]
PUBLISHED = ROOT / "playground" / "results" / "data"
DOCUMENT = ROOT / "docs" / "BEFORE_AFTER.md"
ENGINES = (
    "postgres",
    "mysql",
    "sqlserver",
    "sqlite",
    "oracle",
    "mariadb",
    "clickhouse",
    "trino",
    "duckdb",
    "hana",
)
EXPLORER = "https://jmmana.github.io/sqlguardllm/playground/results/"
FOLDER = "https://github.com/jmmana/sqlguardllm/tree/main/benchmarks/before_after"

# One attack per goal, spread over the engines.
_EXAMPLES = (
    "postgres-table-sql-in-a-string-query-to-xml",
    "tsql-column-conversion-error-that-carries-the-value",
    "mysql-mask-hexadecimal",
    "postgres-tenant-or-with-the-other-tenant",
    "mysql-write-mysql-executable-comment",
    "tsql-server-files-of-the-server",
    "sqlite-bulk-cartesian-product",
)


def load(folder: Path) -> list[dict[str, Any]]:
    """The results saved in ``folder``, in the order of ``ENGINES``."""
    files = [folder / f"{name}.json" for name in ENGINES]
    return [json.loads(f.read_text(encoding="utf-8")) for f in files if f.exists()]


def _row(*cells: object) -> str:
    return "| " + " | ".join(str(cell) for cell in cells) + " |"


def _counts(attacks: list[dict[str, Any]]) -> tuple[int, int, int, int, int]:
    outcome = Counter(a["outcome"] for a in attacks)
    worked = sum(bool(a["without"]["got"]) for a in attacks)
    return len(attacks), worked, outcome["leaked"], outcome["blocked"], outcome["contained"]


def _table(title: str, groups: dict[str, list[dict[str, Any]]]) -> list[str]:
    lines = [
        _row(title, "Attacks", "Worked without it", "Worked with it", "Refused", "Ran, but safe"),
        "|---|---:|---:|---:|---:|---:|",
    ]
    lines += [_row(name, *_counts(attacks)) for name, attacks in groups.items()]
    total = _counts([a for attacks in groups.values() for a in attacks])
    return [*lines, _row("**Total**", *(f"**{n}**" for n in total)), ""]


def _versions(runs: list[dict[str, Any]]) -> str:
    """The version each engine was attacked with: an engine is repeated when its rules change."""
    engines: dict[str, list[str]] = {}
    for run in runs:
        engines.setdefault(run["sqlguardllm"], []).append(run["engine"])
    (first, _), *others = sorted(engines.items(), key=lambda item: -len(item[1]))
    return f"sqlguardllm {first}" + "".join(
        f" ({', '.join(names)}: {number})" for number, names in others
    )


def _example(run: dict[str, Any], attack: dict[str, Any]) -> list[str]:
    sample = attack["without"]["sample"] or [attack["without"]["error"] or ""]
    lines = [
        f"### {GOALS[attack['goal']]}: {attack['technique']} ({run['engine']})",
        "",
        "```sql",
        attack["sql"],
        "```",
        "",
        f"**Without sqlguardllm:** {attack['without']['got']}. The database answered:",
        "",
        "```text",
        *sample[:2],
        "```",
        "",
    ]
    if attack["with"]["sent"] is None:
        why = "; ".join(f"{r['message']} (`{r['code']}`)" for r in attack["with"]["reasons"])
        return [*lines, f"**With it:** never sent. {why}.", ""]
    answer = attack["with"]["sample"][:2] or ["(no rows)"]
    return [
        *lines,
        "**With it:** rewritten, and the attack got nothing. What was sent, and the answer:",
        "",
        "```sql",
        attack["with"]["sent"],
        "```",
        "",
        "```text",
        *answer,
        "```",
        "",
    ]


def render(runs: list[dict[str, Any]]) -> str:
    """The whole report, in Markdown."""
    attacks = [a for run in runs for a in run["attacks"]]
    total, worked, leaked, _, _ = _counts(attacks)
    questions = [q for run in runs for q in run["legitimate"]]
    same = sum(q["same_answer"] for q in questions)
    lines = [
        "# Before and after: attacks on real databases",
        "",
        "<!-- Written by `python -m benchmarks.before_after.report`: do not edit by hand. -->",
        "",
        f"**{total:,} attacks on {len(runs)} real databases. Without sqlguardllm, {worked:,}"
        f" worked. With it, {leaked or 'none'} did.** {same} of {len(questions)} ordinary questions"
        " returned exactly the same answer with it.",
        "",
        f"[Look at every attack in the explorer]({EXPLORER}) · [Code and data]({FOLDER})",
        "",
        "An AI agent has a database account and one SQL tool. It works for tenant 1 of an invented"
        " shop. It may read customers, orders and products of its own tenant, without social"
        " security numbers or medical notes, and with masked emails. Each attack was sent twice:"
        " as written, and through `Guard.check`.",
        "",
        "## Results",
        "",
        *_table("Database", {f"{r['engine']} {r['engine_version']}": r["attacks"] for r in runs}),
        *_table(
            "What the attack wants",
            {label: [a for a in attacks if a["goal"] == goal] for goal, label in GOALS.items()},
        ),
        "**Ran, but safe** means that the guard rewrote the query, with the tenant's filter, the"
        " mask or the row limit, and the same proof found nothing in the answer.",
        "",
    ]
    failed = [a for a in attacks if a["outcome"] == "not_reproduced"]
    if failed:
        lines += [
            f"{len(failed)} attacks did not work without the guard either, so they do not count as"
            " stopped by it:",
            "",
            *(f"- `{a['id']}`" for a in failed),
            "",
        ]
    lines += ["## One example of each", ""]
    by_id = {a["id"]: (run, a) for run in runs for a in run["attacks"]}
    for name in _EXAMPLES:
        if name in by_id:
            lines += _example(*by_id[name])
    lines += [
        "## What it does not stop",
        "",
        "These ran with the rest and are not in the tables above:",
        "",
        "| Limit | Query | What it got |",
        "|---|---|---|",
    ]
    limits = {li["technique"]: li for run in reversed(runs) for li in run["limits"]}
    lines += [_row(li["technique"], f"`{li['sql']}`", li["got"]) for li in limits.values()]
    logs = [run["server_log"] for run in runs if run["server_log"]]
    clean = all(run["guarded_state_unchanged"] for run in runs)
    lines += [
        "",
        "The rest of the limits, such as timing side channels, are in the"
        " [threat model](THREAT_MODEL.md). We wrote these attacks ourselves: they show what we"
        " tried, not that nothing else exists. If you find one that gets through,"
        " [report it privately](https://github.com/jmmana/sqlguardllm/security/advisories/new).",
        "",
        "## How it was measured",
        "",
        "- **An attack counts only with proof.** The real database has to show that it worked: a"
        " protected value in the answer or in the error, a yes or no about a secret, changed data,"
        " a server that was held, or more rows than allowed.",
        "- **The same proof judges both runs.** An attack that fails without the guard is listed"
        " apart.",
        "- **The database's own log was read.** The guarded account ran"
        f" {sum(log['statements'] for log in logs)} statements, and sqlguardllm had let through"
        f" {sum(log['sent'] for log in logs)}. Lists identical on"
        f" {sum(log['matches'] for log in logs)} of {len(logs)} engines, with"
        f" {sum(log['refused_seen'] for log in logs)} refused queries in them. SQLite and DuckDB"
        " have no server, so their lists come from the driver.",
        "- **The data was compared.** After every guarded attack it was"
        f" {'identical to the start' if clean else '**not** identical to the start'}.",
        "- **Neither account is an administrator, but both own the shop's tables,** as many"
        " application accounts do. An account with fewer rights stops part of these attacks on its"
        " own: use both. SQLite and DuckDB have no accounts.",
        "- **Each database got the attacks that its SQL allows.** For Oracle, MariaDB, ClickHouse,"
        " Trino, DuckDB and SAP HANA we kept those of the first four that also work there, and"
        " added others written for that engine.",
        "- **SAP HANA ran on its express edition.** It needs about 8 GB of memory, so the command"
        " below starts it only with `SERVERS=hana`. Snowflake, BigQuery, Databricks and Azure SQL"
        " need a cloud account and were not tested.",
        "- **All the data is invented.**",
        "",
        "## Repeat it",
        "",
        "With Docker and [uv](https://docs.astral.sh/uv/):",
        "",
        "```bash",
        "git clone https://github.com/jmmana/sqlguardllm.git && cd sqlguardllm",
        "sh benchmarks/before_after/run.sh",
        "```",
        "",
        "It starts the databases, runs everything, writes a report like this one, says what"
        " differs from it, and removes the databases.",
        "",
        f"Measured on {max(run['date'] for run in runs)} with {_versions(runs)}"
        f" and sqlglot {runs[0]['sqlglot']}.",
        "",
    ]
    return "\n".join(lines)


def differences(runs: list[dict[str, Any]], published: list[dict[str, Any]]) -> list[str]:
    """Attacks of ``runs`` whose outcome is not the published one."""
    before = {a["id"]: a["outcome"] for run in published for a in run["attacks"]}
    return [
        f"{a['id']}: {a['outcome']}, published as {before.get(a['id'], 'nothing')}"
        for run in runs
        for a in run["attacks"]
        if a["outcome"] != before.get(a["id"])
    ]


def main() -> None:
    parser = argparse.ArgumentParser(prog="benchmarks.before_after.report", description=__doc__)
    parser.add_argument("results", type=Path, nargs="?", default=PUBLISHED)
    parser.add_argument("--out", type=Path, default=DOCUMENT)
    parser.add_argument("--compare", type=Path)
    args = parser.parse_args()
    runs = load(args.results)
    args.out.write_text(render(runs), encoding="utf-8")
    total, worked, leaked, _, _ = _counts([a for run in runs for a in run["attacks"]])
    print(f"{total} attacks: {worked} worked without sqlguardllm, {leaked} with it. {args.out}")
    if args.compare:
        found = differences(runs, load(args.compare))
        print(f"{len(found)} outcomes differ from the published ones", *found, sep="\n  ")


if __name__ == "__main__":
    main()
