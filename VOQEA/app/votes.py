from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.i18n import tr
from app.models import Notification, User

SUSPICIOUS_ACTIVITY_WINDOW = timedelta(minutes=10)
SUSPICIOUS_ACTIVITY_THRESHOLD = 5


async def queue_suspicious_vote_alerts(
    session: AsyncSession,
    admin_ids: set[int],
    *,
    vote_id: int,
    source: str,
    voter_id: int,
    recent_count: int,
) -> None:
    for admin_id in admin_ids:
        language = await session.scalar(
            select(User.language).where(User.telegram_id == admin_id)
        )
        payload = tr(language or "uz", "suspicious_vote_alert").format(
            user_id=voter_id,
            count=recent_count,
        )
        session.add(
            Notification(
                telegram_id=admin_id,
                kind="suspicious_vote",
                payload=payload,
                idempotency_key=f"suspicious-{source}-{vote_id}-{admin_id}",
            )
        )
