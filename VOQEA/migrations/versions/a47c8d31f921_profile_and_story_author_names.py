"""Add editable display and story author names.

Revision ID: a47c8d31f921
Revises: 2b6f34ac9d01
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import Column, String

revision: str = "a47c8d31f921"
down_revision: str | None = "2b6f34ac9d01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", Column("display_name", String(length=120), nullable=True))
    op.add_column("stories", Column("author_name", String(length=120), nullable=True))


def downgrade() -> None:
    op.drop_column("stories", "author_name")
    op.drop_column("users", "display_name")
