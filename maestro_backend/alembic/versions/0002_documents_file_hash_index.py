"""Index documents by (user_id, metadata_->>'file_hash') for upload deduplication.

Every upload looks for an existing document with the same hash for the same
user; without this expression index that is a scan of the user's documents.
Matches the Index declared in database/models.py (Document.__table_args__).

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-13
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0002"
down_revision: Union[str, Sequence[str], None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_documents_user_file_hash "
        "ON documents (user_id, (metadata_ ->> 'file_hash'))"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_documents_user_file_hash")
