# BIRD dev: 11 execution_error (timeout) queries

All 11 are `interrupted` at the 30 s limit when the guard-rewritten SQL runs on the doubled database
(db: `card_games` and `california_schools`). `timeouts.py` re-times each one on the original DB,
the restricted (tenant 1) DB and the doubled DB, with a 60 s cap. `timeouts.json` is partial: the machine was slow and the run was stopped after the first rows.
Times of the rows persisted:

| query | gold, original DB (s) | gold, restricted (s) | gold, doubled (s) | rewritten, doubled (s) |
|---|---|---|---|---|
| bird-dev-84 | 0.01 | 0.01 | 0.02 | >60 |
| bird-dev-346 | 0.07 | 0.11 | 0.30 | >60 |
| bird-dev-351 | 0.12 | 0.19 | 0.57 | >60 |
| bird-dev-369 | 0.12 | 0.11 | 0.16 | >60 |
| bird-dev-381 | 0.12 | 0.26 | 0.59 | >60 |

(Earlier runs with the first version of the script, cap 180 s then 60 s, gave the same pattern for
bird-dev-409, -415, -483, -484: gold 0.11-0.14 s on the original DB, 0.5-0.6 s doubled, rewritten above cap.
Those rows were not persisted. The remaining 2 of the 11 were not timed individually.)

Finding: gold is well under a second on the same doubled DB, so the timeouts are caused by the rewrite,
not by DB size. EXPLAIN QUERY PLAN (kept in `timeouts.json`) shows why. Example, `cards JOIN foreign_data ON uuid`:

- gold: `SCAN T2`, `SEARCH T1 USING AUTOMATIC COVERING INDEX (uuid=?)` (join key used)
- rewritten (`(SELECT * FROM cards WHERE tenant_id = 1) AS T1`, flattened): `SCAN foreign_data`,
  `SEARCH cards USING AUTOMATIC PARTIAL COVERING INDEX (tenant_id=?)`: the planner builds its automatic
  index on `tenant_id`, not on the join key `uuid`, so every outer row probes a bucket that holds half the
  table (the constant tenant predicate is in the index, the join predicate becomes a post-filter): a
  near-cartesian scan.
- A second shape (bird-dev-84): a self-join through a `GROUP BY ... LIMIT 2` subquery gets its join order
  flipped (`SCAN schools` outer instead of the 2-row `T2`), also quadratic.

So yes: the row-filter subquery wrapping changes the SQLite plan and defeats the automatic join index.
Caveat that matters for interpretation: `augment.py` recreates tables and does NOT copy indexes, so neither
gold nor rewritten has the original indexes. On the real BIRD databases (with their indexes, if any) the
effect may be smaller; we did not measure that. Not changed: `src/` is untouched. A guard-side mitigation
to evaluate in a separate PR would be to emit the filter as a plain `WHERE`/`ON` predicate on the original
table reference instead of a derived table (SQLite flattens, but the tenant constant still competes for
the automatic index), or to document that tenant_id needs a real index.
