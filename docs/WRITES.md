# Controlled writes design

Status: proposed. See [issue #170](https://github.com/jmmana/sqlguardllm/issues/170).

## Policy and database boundary

The existing read-only API and credentials remain the default. A separate opt-in write service needs its own credential, database identity, target table allowlist and immutable request context supplied by the host. The initial grammar accepts single-table INSERT, UPDATE and DELETE with explicitly permitted columns. Row predicates scope updates and deletes. Inserts must satisfy the same row policy using the final values, including any values populated by the database. The write API must reject any operation whose final-row policy cannot be evaluated reliably.

## Proposal and approval

A proposal evaluates the change in a transaction that always rolls back. The response exposes only policy-approved preview columns and the affected count. Store the exact reviewed operation, tenant context, target keys and before/after fingerprints under an opaque change identifier bound to the session and policy revision.

Database rollback covers transactional effects. Sequences, external calls, nontransactional tables and some trigger effects can survive rollback. Use a dedicated test fixture with a transactional trigger for preview validation. Production targets require a documented operator assertion about trigger effects and transactional behavior.

An approval must identify the proposal and expected impact. Missing elicitation support, a declined or expired response, missing context, or a changed policy must stop execution under the default approval policy. A proposal can be applied at most once even when requests race or retry.

## Apply and undo

Recheck the policy inside the apply transaction. Compare the reviewed row identities and before/after fingerprints as well as the affected count. A matching count alone can conceal changes to different rows. Cancel on drift, capture failure or a limit violation.

Undo needs an unambiguous stable key and compares the current state to the recorded post-image. Restore only the original reviewed rows within the same scope. Design force-undo as a separately authorized action that still checks tenant scope. The undo transaction must also enforce its row bound.

A local ledger and a database transaction have independent commit boundaries. Recovery must distinguish an operation that rolled back from a committed operation whose client never received an acknowledgement. The design needs durable coordination with an operation identifier or a database-local record before it can report reliable undo. Store before-images with restrictive permissions, retention and purge controls.

## Engine verification

| Engine | Required checks |
| --- | --- |
| SQL Server | Bounded write, stable identities, rollback, undo and a transactional trigger fixture |
| PostgreSQL 16 | Row locks, scoped write, matching snapshots and rollback on drift |
| PostgreSQL 18 | Same behavior with native before/after capture |
| MySQL 8 | InnoDB transaction, scoped write, rollback and drift-safe undo |

Exercise approval refusal, session isolation, affected-row limits and concurrent application on synthetic fixtures. Verify the read-only entry points keep their existing behavior.
