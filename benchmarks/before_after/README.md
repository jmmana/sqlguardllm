# Before and after

Sends SQL attacks to ten real databases (PostgreSQL, MySQL, SQL Server, SQLite, Oracle, MariaDB, ClickHouse, Trino, DuckDB and SAP HANA), 2,162 in all, twice: as written, and through sqlguardllm. The results are in the [report](../../docs/BEFORE_AFTER.md) and, query by query, in the [explorer](https://jmmana.github.io/sqlguardllm/playground/results/).

## Repeat everything

Needs Docker with Compose, and [uv](https://docs.astral.sh/uv/). No API key.

```bash
sh benchmarks/before_after/run.sh
```

It starts seven database servers that only your machine can reach, with a password made for that run. Then it attacks them, SQLite and DuckDB, writes the results and a report to `before-after-results/`, lists every outcome that is not the published one, and removes the containers, their network and their volumes, also after an error or Ctrl+C. The first run downloads the images. It ends with an error if an attack got through or an ordinary question changed.

All seven together need about 10 GB of memory. To run only some of them:

```bash
SERVERS="postgres mysql" sh benchmarks/before_after/run.sh
```

To attack a published version instead of this checkout, for example the one before the fixes that this benchmark led to:

```bash
VERSION=1.4.0 sh benchmarks/before_after/run.sh
```

CI runs the Oracle, MariaDB, ClickHouse, Trino, DuckDB and SAP HANA parts on every pull request ([`engines.yml`](../../.github/workflows/engines.yml)).

## SAP HANA

It needs about 8 GB of memory and a 2 GB download, and the run accepts the licence of [SAP HANA, express edition](https://hub.docker.com/r/saplabs/hanaexpress), so it only starts when you ask for it:

```bash
SERVERS=hana sh benchmarks/before_after/run.sh
```

It also runs the 133 SAP Business One style questions of [`test_hana_engines.py`](../../tests/engines/test_hana_engines.py). `SQLGUARD_HANA_CPUS` limits its processors (2 by default).

## Only SQLite, no Docker

```bash
uv run python -m benchmarks.before_after --engine sqlite --out before-after-results
```

## Your own servers

Set the administrator URL of the engine (`SQLGUARD_PG_URL`, `SQLGUARD_MYSQL_URL`, `SQLGUARD_ORACLE_URL`...; `run.sh` has one of each) and pass `--engine` with its name. **Use a throwaway server:** the run drops and creates a database or schema for the shop and the accounts `app_plain` and `app_guarded`, turns on the log or the audit of the server, and sends real attacks.

## What is in the folder

| File | What it is |
|---|---|
| [`shop.py`](shop.py) | The invented data, the values that must never come out, and the policy |
| [`attacks.py`](attacks.py) | The attacks, the known limits and the ordinary questions |
| [`more_attacks.py`](more_attacks.py), [`inherited.json`](inherited.json) | The same for the last six databases: their own attacks, and which of the first ones also work there |
| [`engines.py`](engines.py), [`more_engines.py`](more_engines.py) | The databases: accounts, reset, comparison of the data, and the server's log |
| [`runner.py`](runner.py) | Runs each attack twice and judges both runs with the same proof |
| [`report.py`](report.py) | Writes the report from the saved results |
| [`run.sh`](run.sh), [`compose.yaml`](compose.yaml) | The one command |

The saved results are in [`playground/results/data`](../../playground/results/data). [`tests/test_before_after.py`](../../tests/test_before_after.py) takes the guard's decision on every saved query again, and repeats the SQLite part.

## Add an attack

Add one line to `attacks.py` with what it is after, how it tries, the SQL and the proof. **If it gets through, don't open an issue or a pull request:** [report it privately](https://github.com/jmmana/sqlguardllm/security/advisories/new).
