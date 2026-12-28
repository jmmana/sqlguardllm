# Before and after

Sends about 300 SQL attack techniques to four real databases (PostgreSQL, MySQL, SQL Server and SQLite), twice: as written, and through sqlguardllm. The results are in the [report](../../docs/BEFORE_AFTER.md) and, query by query, in the [explorer](https://jmmana.github.io/sqlguardllm/playground/results/).

## Repeat everything

Needs Docker with Compose, and [uv](https://docs.astral.sh/uv/). No API key.

```bash
sh benchmarks/before_after/run.sh
```

It starts three databases that only your machine can reach, with a password made for that run. Then it attacks the four engines, writes the results and a report to `before-after-results/`, lists every outcome that is not the published one, and removes the containers, their network and their volumes, also after an error or Ctrl+C. The first run downloads the images. It ends with an error if an attack got through or an ordinary question changed.

SQL Server needs about 2 GB of memory. Without it:

```bash
SERVERS="postgres mysql" sh benchmarks/before_after/run.sh
```

To attack a published version instead of this checkout, for example the one before the fixes that this benchmark led to:

```bash
VERSION=1.2.2 sh benchmarks/before_after/run.sh
```

## Only SQLite, no Docker

```bash
uv run python -m benchmarks.before_after --engine sqlite --out before-after-results
```

## Your own servers

Set `SQLGUARD_PG_URL`, `SQLGUARD_MYSQL_URL` or `SQLGUARD_MSSQL_URL` to an administrator URL, and pass `--engine postgres`, `mysql` or `sqlserver`. **Use a throwaway server:** the run drops and creates the database `sqlguard_shop` and the accounts `app_plain` and `app_guarded`, turns on the general log in MySQL, and sends real attacks.

## What is in the folder

| File | What it is |
|---|---|
| [`shop.py`](shop.py) | The invented data, the values that must never come out, and the policy |
| [`attacks.py`](attacks.py) | The attacks, the known limits and the ordinary questions |
| [`engines.py`](engines.py) | The four databases: accounts, reset, comparison of the data, and the server's log |
| [`runner.py`](runner.py) | Runs each attack twice and judges both runs with the same proof |
| [`report.py`](report.py) | Writes the report from the saved results |
| [`run.sh`](run.sh), [`compose.yaml`](compose.yaml) | The one command |

The saved results are in [`playground/results/data`](../../playground/results/data). [`tests/test_before_after.py`](../../tests/test_before_after.py) takes the guard's decision on every saved query again, and repeats the SQLite part.

## Add an attack

Add one line to `attacks.py` with what it is after, how it tries, the SQL and the proof. **If it gets through, don't open an issue or a pull request:** [report it privately](https://github.com/jmmana/sqlguardllm/security/advisories/new).
