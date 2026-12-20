"""Create VOQEA schema and migrate the existing bot tables.

Revision ID: 5d224650755e
Revises:
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import inspect

from migrations.schema_v1 import Base

revision: str = "5d224650755e"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NEW_TABLES = ("reactions", "follows", "bookmarks")


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind, checkfirst=True)

    for table in Base.metadata.sorted_tables:
        existing_columns = {
            column["name"] for column in inspect(bind).get_columns(table.name)
        }
        for column in table.columns:
            if column.name not in existing_columns:
                op.add_column(table.name, column._copy())

    for table in Base.metadata.sorted_tables:
        for index in table.indexes:
            index.create(bind=bind, checkfirst=True)


def downgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    for table_name in _NEW_TABLES:
        if inspector.has_table(table_name):
            Base.metadata.tables[table_name].drop(bind=bind, checkfirst=True)

    for table_name, index_name in (
        ("stories", "ix_stories_feed"),
        ("stories", "ix_stories_category_feed"),
        ("stories", "ix_stories_language_feed"),
        ("stories", "ix_stories_popular"),
        ("notifications", "ix_notifications_pending"),
        ("notifications", "uq_notifications_idempotency_key"),
    ):
        if inspector.has_table(table_name):
            index_names = {item["name"] for item in inspect(bind).get_indexes(table_name)}
            if index_name in index_names:
                op.drop_index(index_name, table_name=table_name)
