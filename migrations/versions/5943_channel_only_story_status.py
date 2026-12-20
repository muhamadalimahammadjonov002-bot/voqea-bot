"""Add story publication destination.

Revision ID: 5943channel
Revises: a47c8d31f921
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import Column, String, inspect

revision: str = "5943channel"
down_revision: str | None = "a47c8d31f921"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    existing_columns = {
        column["name"]
        for column in inspect(op.get_bind()).get_columns("stories")
    }
    if "publication_destination" in existing_columns:
        return
    op.add_column(
        "stories",
        Column(
            "publication_destination",
            String(length=20),
            nullable=False,
            server_default="app",
        ),
    )


def downgrade() -> None:
    op.drop_column("stories", "publication_destination")
