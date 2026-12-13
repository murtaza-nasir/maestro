"""Remove null top-level sections from users.settings.

The settings UI round-trips unset sections (e.g. research_parameters) as JSON
null, and older code stored them as-is. Much of the code reads
``user.settings.get("research_parameters", {}).get(key)``, which only defaults
when the key is absent, so a stored null crashed mission creation and every
dynamic setting lookup. New writes are normalised in crud.update_user_settings;
this cleans rows written before that. Only top-level null values are removed.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-13
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0003"
down_revision: Union[str, Sequence[str], None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE users
        SET settings = COALESCE(
            (SELECT jsonb_object_agg(key, value)
               FROM jsonb_each(settings)
              WHERE jsonb_typeof(value) <> 'null'),
            '{}'::jsonb)
        WHERE settings IS NOT NULL
          AND jsonb_typeof(settings) = 'object'
          AND EXISTS (SELECT 1 FROM jsonb_each(settings) WHERE jsonb_typeof(value) = 'null')
        """
    )


def downgrade() -> None:
    # Data cleanup only; removed nulls carried no information.
    pass
