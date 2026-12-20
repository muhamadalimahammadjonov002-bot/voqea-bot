from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.i18n import tr
from app.models import Notification, Referral, User

REFERRAL_REWARD_POINTS = 5


async def qualify_referral_for_action(
    session: AsyncSession,
    referred_id: int,
    *,
    channel_member: bool,
) -> bool:
    if not channel_member:
        return False
    referral = await session.scalar(
        select(Referral)
        .where(
            Referral.referred_id == referred_id,
            Referral.qualified.is_(False),
        )
        .with_for_update()
    )
    if referral is None:
        return False
    referrer = await session.scalar(
        select(User).where(User.telegram_id == referral.referrer_id)
    )
    if referrer is None:
        return False

    referral.qualified = True
    referral.qualified_at = datetime.now(UTC)
    referrer.referral_points += REFERRAL_REWARD_POINTS
    session.add(
        Notification(
            telegram_id=referrer.telegram_id,
            kind="referral",
            payload=tr(referrer.language, "referral_qualified"),
            idempotency_key=f"referral-qualified-{referred_id}",
        )
    )
    return True
