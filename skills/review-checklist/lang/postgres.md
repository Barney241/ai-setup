# PostgreSQL

Engine specifics behind the general "Data and migrations" checks.

## Migrations

- `CREATE INDEX` on a populated table without `CONCURRENTLY` blocks writes.
  `CONCURRENTLY` can't run inside a transaction, so check the migration
  tool's per-file transaction setting.
- New nullable column used in a comparison (`lease_until < NOW()`): `NULL`
  never matches, so existing rows need a backfill in the same migration.
- `ADD COLUMN ... NOT NULL DEFAULT <volatile>` and `ALTER COLUMN TYPE`
  rewrite the table under an exclusive lock.
- Foreign keys don't get an index automatically; add one on the
  referencing column.
- `DROP DATABASE ... WITH (FORCE)` or `TRUNCATE` in anything that can reach
  a shared environment.

## Types and queries

- Money in `DOUBLE PRECISION` / `REAL`: use `NUMERIC(p, s)`.
- `timestamp` without time zone for instants: use `timestamptz`.
- Queue claims without `FOR UPDATE SKIP LOCKED`, or two `UPDATE`s that must
  agree running outside one transaction.
- Dedup checked in code instead of a unique constraint plus
  `ON CONFLICT`.
