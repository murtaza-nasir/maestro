# Legacy SQL (history only)

These files are the hand-written, hand-applied SQL migrations that existed before MAESTRO
adopted Alembic. **Nothing runs them.** The postgres container no longer mounts this folder,
and the backend no longer executes it.

Their effect is folded into Alembic revision `0001` (new installs) and
`database/legacy_catchup.py` (installs created before Alembic):

| File | Became |
|---|---|
| `03-add-chat-settings.sql` | `chats.settings` + GIN index |
| `03-sparse-embeddings.sql`, `04-pgvector.sql` | `document_chunks` table, `vector(1024)` column, GIN and HNSW indexes |
| `05-clean-depends-on-steps.sql` | data cleanup, still executed (idempotent) by the catch-up step |
| `06-add-mission-document-group.sql` | `missions.generated_document_group_id`, `document_groups.source_mission_id`, `auto_generated` |
| `07-research-report-versions.sql` | `research_reports` table, `missions.current_report_version`, trigger |
| `08-fix-cascade-deletes.sql` | `ON DELETE CASCADE` on `research_reports.mission_id` |

The old root `init-db/01-schema.sql` (which began with `DROP TABLE ... CASCADE`) was removed;
it remains in git history. For new schema changes, see
`docs/architecture/database-migrations.md`.
