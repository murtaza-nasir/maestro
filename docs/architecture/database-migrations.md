# Database Migrations

MAESTRO manages its PostgreSQL schema with [Alembic](https://alembic.sqlalchemy.org/).
The schema is defined by the SQLAlchemy models in `maestro_backend/database/models.py`;
every change to it ships as a revision in `maestro_backend/alembic/versions/`.

You do not run anything by hand to upgrade: the backend applies pending migrations every
time it starts.

## How upgrades run

`start.sh` runs `python -m database.init_postgres`, which calls `database/migrate.py`.
That takes a Postgres advisory lock (so several containers starting together cannot
race) and then looks at the database:

| Database state | What happens |
|---|---|
| Empty (new install) | `alembic upgrade head` creates the whole schema. |
| Has an `alembic_version` row | `alembic upgrade head` applies whatever is new. |
| Has MAESTRO tables but no `alembic_version` (installed before Alembic) | An idempotent catch-up step (`database/legacy_catchup.py`) adds anything the old install is missing, the baseline revision `0001` is stamped, then `alembic upgrade head` runs. No data is deleted or rewritten. |

If a migration fails, `init_postgres` exits non-zero and the error is in the backend log.
Nothing is half-applied: schema changes run in a transaction (PostgreSQL has transactional DDL).

The postgres container itself only enables the `uuid-ossp` and `vector` extensions
(`init-db/00-extensions.sql`); it no longer creates tables.

Check where a database is:

```bash
docker compose exec backend python -m database.migrate --status
# state=versioned current=0001 head=0001
docker compose exec backend alembic current
```

## Creating a new migration

1. Change the models in `maestro_backend/database/models.py`.
2. Generate a revision from inside the backend container (it compares the models with the
   running database):

   ```bash
   docker compose exec backend alembic revision --autogenerate -m "add foo to missions"
   ```

   The file appears in `maestro_backend/alembic/versions/` on the container filesystem. If
   `maestro_backend` is not bind-mounted, copy it out:
   `docker compose cp backend:/app/alembic/versions/. maestro_backend/alembic/versions/`.
3. **Read the generated file.** Autogenerate misses some things (renames show up as a drop
   plus an add, so edit those into `op.alter_column` / `op.rename_table`) and you must add
   data migrations yourself. For a new NOT NULL column on an existing table, give it a
   `server_default` or backfill first.
4. Rebuild/restart the backend; the revision is applied on startup. Or apply it directly:
   `docker compose exec backend alembic upgrade head`.
5. Verify the models and the database agree: `docker compose exec backend alembic check`
   prints `No new upgrade operations detected.`

Guidelines: one logical change per revision; never edit a revision that has been released;
write a working `downgrade()`; avoid importing application code in revisions (use `sa.*` and
`op.*` so old revisions keep working when the models change).

## Rolling back

```bash
docker compose exec backend alembic downgrade -1        # one revision
docker compose exec backend alembic downgrade 0001      # to a specific revision
```

Downgrading the baseline (`0001`) drops the entire application schema; do not do that on a
database you care about. Always take a backup before an upgrade you may need to undo:

```bash
docker compose exec postgres pg_dump -U maestro_user maestro_db > maestro_backup.sql
```

Note that the backend re-applies migrations on its next start, so after a downgrade either
pin the older image or stop the backend.

## Things that are intentionally not in `models.py`

Alembic (`alembic/env.py`) ignores or special-cases these so `alembic check` stays clean:

* `document_chunks.dense_embedding` is a pgvector `vector(1024)` column; the ORM maps it as
  `Text`. The type is not compared.
* HNSW / GIN indexes on `document_chunks`, the `update_updated_at_column()` trigger and its
  triggers, and `ON DELETE CASCADE / SET NULL` rules live in the database only. Extra
  indexes and unique constraints that models do not declare are never dropped by autogenerate.
* `users.username/email/hashed_password` are `NOT NULL` in the database but nullable in the
  model.

## Older SQL files

The hand-run SQL migrations that preceded Alembic are kept for history in
`maestro_backend/alembic/legacy_sql/` and are never executed (apart from the idempotent
`05-clean-depends-on-steps.sql` data cleanup used by the catch-up step).
