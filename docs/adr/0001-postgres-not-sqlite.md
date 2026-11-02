# 0001. Keep Postgres for SIVART OS (not SQLite)

Status: accepted, 2026-11-02

## Context

The SIVART OS brief asked for local SQLite. SIVART already stores approvals and an append-only audit log in Postgres,
and its safety rests on database features SQLite lacks: a least-privilege application role, column-level `GRANT`s,
append-only triggers, and `JSONB`. CI and `tests/integration/test_db_privileges.py` assert those denials.

## Decision

Runs, run events and artifacts go in Postgres through Alembic migration `0006`, under the same roles and tests.
No SQLite database is added.

## Consequences

- One source of truth and one migration chain; no second backup path.
- Postgres must be running (Docker) for the API and worker. Local development already needs it.
- Full-text search for memory will use Postgres (`tsvector`) when that phase is built.
