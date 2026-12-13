-- Runs once, when the postgres container initialises an EMPTY data volume.
--
-- This is the only SQL the postgres container runs. The schema itself (tables,
-- indexes, constraints, pgvector columns) is created and upgraded by Alembic when
-- the backend starts: see maestro_backend/alembic/ and docs/DATABASE_MIGRATIONS.md.
-- The backend also runs CREATE EXTENSION IF NOT EXISTS, so this file is a
-- convenience for tools that connect to the database before the backend has run.

-- UUID generation (uuid_generate_v4)
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- pgvector for similarity search
CREATE EXTENSION IF NOT EXISTS vector;
