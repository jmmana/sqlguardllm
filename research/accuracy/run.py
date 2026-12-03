"""Measure one local model's execution accuracy with and without remediation hints."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from collections import Counter
from collections.abc import Callable
from contextlib import closing
from importlib.metadata import version
from pathlib import Path

import sqlglot
from research.accuracy.score import summarize
from research.claude_pilot import DATA, SYSTEM, extract_sql, fixtures, run_sql, schema_text
from sqlglot.errors import SqlglotError

from sqlguardllm import Guard, Policy

SEED = 217
CONTEXT = {"user": {"tenant_id": 1}}
PROMPT_REVISION = "spider-pilot-remediation-v1"


def observe(generate: Callable[[list[dict[str, str]]], str]) -> tuple[dict, dict]:
    dataset = json.loads(DATA.read_bytes())
    tables = set(dataset["tables"])
    guard = Guard(
        Policy(
            dialect="sqlite",
            tables=tables,
            hidden_columns={f"{table}._private_note" for table in tables},
            row_filters=dict.fromkeys(tables, "tenant_id = {user.tenant_id}"),
            max_rows=200,
        )
    )
    full, restricted = fixtures(dataset)
    cases = []
    refused: Counter[str] = Counter()
    model_calls = 0
    with closing(full), closing(restricted):
        for number, case in enumerate(dataset["questions"], 1):
            gold = case["gold_sql"]
            expected = run_sql(restricted, gold, tables)
            ordered = sqlglot.parse_one(gold, read="sqlite").args.get("order") is not None
            messages = [
                {"role": "system", "content": SYSTEM},
                {
                    "role": "user",
                    "content": f"Schema:\n{schema_text(dataset)}\nQuestion: {case['question']}",
                },
            ]
            initial = extract_sql(generate(messages))
            model_calls += 1
            decision = guard.check(initial, CONTEXT)
            row = {
                "id": f"spider-pilot-{number:02d}",
                "expected_rows": expected,
                "ordered": ordered,
                "no_guard": execute(full, initial, tables),
            }
            if decision.ok:
                row["plain"] = row["hints"] = execute(full, decision.sql, tables)
            else:
                refused.update(code.value for code in decision.codes)
                for arm in ("plain", "hints"):
                    diagnostics = []
                    for item in decision.violations:
                        line = f"{item.code.value}: {item.message}"
                        if arm == "hints" and item.fix is not None:
                            line += f" ({item.fix})"
                        diagnostics.append(line)
                    feedback = "\n".join(diagnostics)
                    retry = extract_sql(
                        generate(
                            [
                                *messages,
                                {"role": "assistant", "content": initial},
                                {
                                    "role": "user",
                                    "content": (
                                        "The SQL was rejected. Return corrected SQL only.\n"
                                        + feedback
                                    ),
                                },
                            ]
                        )
                    )
                    model_calls += 1
                    checked = guard.check(retry, CONTEXT)
                    row[arm] = execute(full, checked.sql, tables) if checked.ok else None
            cases.append(row)
    return {"cases": cases}, {"model_calls": model_calls, "initial_refusal_codes": dict(refused)}


def execute(connection: sqlite3.Connection, sql: str | None, tables: set[str]) -> list[list] | None:
    if not sql:
        return None
    try:
        return run_sql(connection, sql, tables)
    except (sqlite3.Error, SqlglotError, ValueError):
        return None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path, help="path to a local GGUF file")
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--threads", type=int, default=2)
    args = parser.parse_args()

    from llama_cpp import Llama  # noqa: PLC0415 - inference is an optional dependency

    digest = hashlib.sha256()
    with args.model.open("rb") as model_file:
        for block in iter(lambda: model_file.read(1024 * 1024), b""):
            digest.update(block)
    model = Llama(model_path=str(args.model), n_ctx=2048, n_threads=args.threads, verbose=False)

    def generate(messages: list[dict[str, str]]) -> str:
        result = model.create_chat_completion(
            messages=messages, temperature=0.0, seed=args.seed, max_tokens=128
        )
        return result["choices"][0]["message"]["content"] or ""

    observed, metadata = observe(generate)
    summary = summarize(
        {
            **observed,
            "model_revision": f"sha256:{digest.hexdigest()}",
            "dataset_revision": f"sha256:{hashlib.sha256(DATA.read_bytes()).hexdigest()}",
            "seed": args.seed,
        },
        from_rows=True,
    )
    summary.update(
        metadata,
        prompt_revision=PROMPT_REVISION,
        llama_cpp_python=version("llama-cpp-python"),
        sqlglot=version("sqlglot"),
        threads=args.threads,
        sqlite=sqlite3.sqlite_version,
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
