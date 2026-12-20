"""Qualify referral rewards and flag suspicious voting activity.

Revision ID: 2b6f34ac9d01
Revises: 5d224650755e
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import Boolean, Column, DateTime, case, false, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from migrations.schema_v1 import Reaction, User, Vote

revision: str = "2b6f34ac9d01"
down_revision: str | None = "5d224650755e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "referrals",
        Column("qualified", Boolean(), server_default=false(), nullable=False),
    )
    op.add_column(
        "referrals",
        Column("qualified_at", DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "votes",
        Column("suspicious", Boolean(), server_default=false(), nullable=False),
    )
    op.add_column(
        "reactions",
        Column("suspicious", Boolean(), server_default=false(), nullable=False),
    )
    bind = op.get_bind()
    insert = sqlite_insert if bind.dialect.name == "sqlite" else pg_insert
    legacy_reactions = (
        select(
            Vote.story_id,
            User.id,
            case((Vote.value < 0, "sad"), else_="like"),
            Vote.created_at,
        )
        .join(User, User.telegram_id == Vote.telegram_id)
        .where(Vote.value != 0)
    )
    statement = (
        insert(Reaction.__table__)
        .from_select(
            ["story_id", "user_id", "kind", "created_at"],
            legacy_reactions,
        )
        .on_conflict_do_nothing(index_elements=["story_id", "user_id"])
    )
    bind.execute(statement)


def downgrade() -> None:
    op.drop_column("reactions", "suspicious")
    op.drop_column("votes", "suspicious")
    op.drop_column("referrals", "qualified_at")
    op.drop_column("referrals", "qualified")
