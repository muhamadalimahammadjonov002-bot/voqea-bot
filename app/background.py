import asyncio
import logging

from sqlalchemy.exc import SQLAlchemyError

from app.db import MINIMUM_CONTEST_SCORE, Database
from app.handlers import leaderboard_text
from app.i18n import tr

logger = logging.getLogger(__name__)


async def run_contest_scheduler(db: Database) -> None:
    settings = db.settings
    if settings is None:
        raise RuntimeError("Database settings must be initialized before the scheduler starts")
    while True:
        try:
            await db.recover_orphaned_processing_stories()
            activated = await db.activate_scheduled_contests()
            for contest in activated:
                announcement = (
                    f"🏆 Contest boshlandi: {contest.title}\n"
                    f"Bugun: {contest.starts_at.isoformat()} — {contest.ends_at.isoformat()}"
                )
                await db.queue_notification(
                    0,
                    "channel_announcement",
                    announcement,
                    idempotency_key=f"contest-started-channel-{contest.id}",
                )
                await db.queue_broadcast(
                    "contest_started",
                    f"🏆 Contest boshlandi: {contest.title}",
                    idempotency_key=f"contest-started-{contest.id}",
                )
            ended = await db.end_expired_contests()
            for contest in ended:
                await db.award_contest_points(contest.id)
                summary = await leaderboard_text(db, "uz", contest.id)
                entries = await db.get_leaderboard(limit=50, contest_id=contest.id)
                winners = [
                    (story, score)
                    for story, score in entries
                    if score >= MINIMUM_CONTEST_SCORE
                ][:3]
                if not winners:
                    summary = f"{summary}\n\n{tr('uz', 'contest_no_qualifying_winners')}"
                await db.queue_notification(
                    0,
                    "channel_announcement",
                    f"🏁 Contest yakunlandi: {contest.title}\n\n{summary}",
                    idempotency_key=f"contest-ended-channel-{contest.id}",
                )
                await db.queue_broadcast(
                    "contest_ended",
                    f"🏁 Contest yakunlandi: {contest.title}\n\n{summary}",
                    idempotency_key=f"contest-ended-{contest.id}",
                )
                for rank, (story, score) in enumerate(winners, start=1):
                    await db.queue_notification(
                        story.telegram_id,
                        "contest_winner",
                        f"🏆 Contest #{contest.id} natijasida {rank}-o‘rinni egalladingiz! "
                        f"Ball: {score}",
                        idempotency_key=(
                            f"contest-winner-{contest.id}-{story.telegram_id}"
                        ),
                    )
        except SQLAlchemyError:
            logger.exception("Contest scheduler database operation failed")
        except Exception:
            logger.exception("Contest scheduler iteration failed")
        await asyncio.sleep(60)
