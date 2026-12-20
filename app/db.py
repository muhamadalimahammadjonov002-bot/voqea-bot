import json
from datetime import UTC, datetime, timedelta

from sqlalchemy import (
    String,
    case,
    cast,
    exists,
    func,
    inspect,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.engine import create_async_engine_for_url
from app.models import (
    Base,
    Contest,
    ModerationAction,
    Notification,
    Reaction,
    Referral,
    Story,
    User,
)
from app.referrals import qualify_referral_for_action
from app.votes import (
    SUSPICIOUS_ACTIVITY_THRESHOLD,
    SUSPICIOUS_ACTIVITY_WINDOW,
    queue_suspicious_vote_alerts,
)

MINIMUM_CONTEST_SCORE = 3

class Database:
    def __init__(self, url: str):
        self.settings: Settings | None = None
        self.engine = create_async_engine_for_url(url)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False, class_=AsyncSession)

    async def init(self):
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(self._ensure_story_contest_column)
            await conn.run_sync(self._ensure_professional_columns)

    def _ensure_story_contest_column(self, conn):
        columns = {column["name"] for column in inspect(conn).get_columns("stories")}
        if "contest_id" not in columns:
            conn.execute(text("ALTER TABLE stories ADD COLUMN contest_id INTEGER"))

    def _ensure_professional_columns(self, conn):
        story_columns = {column["name"] for column in inspect(conn).get_columns("stories")}
        if "content_hash" not in story_columns:
            conn.execute(text("ALTER TABLE stories ADD COLUMN content_hash VARCHAR(64)"))
        if "rejected_reason" not in story_columns:
            conn.execute(text("ALTER TABLE stories ADD COLUMN rejected_reason TEXT"))
        user_columns = {column["name"] for column in inspect(conn).get_columns("users")}
        if "streak" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN streak INTEGER DEFAULT 0"))
        if "last_active_date" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN last_active_date DATETIME"))
        if "blocked" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN blocked BOOLEAN DEFAULT 0"))
        if "referral_points" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN referral_points INTEGER DEFAULT 0"))
        if "contest_points" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN contest_points INTEGER DEFAULT 0"))
        if "notifications_enabled" not in user_columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN notifications_enabled BOOLEAN DEFAULT 1"))
        contest_columns = {column["name"] for column in inspect(conn).get_columns("contests")}
        if "status" not in contest_columns:
            conn.execute(text("ALTER TABLE contests ADD COLUMN status VARCHAR(20) DEFAULT 'active'"))
        if "starts_at" not in contest_columns:
            conn.execute(text("ALTER TABLE contests ADD COLUMN starts_at DATETIME"))
        if "ends_at" not in contest_columns:
            conn.execute(text("ALTER TABLE contests ADD COLUMN ends_at DATETIME"))
        if "prize_pool" not in contest_columns:
            conn.execute(text("ALTER TABLE contests ADD COLUMN prize_pool INTEGER DEFAULT 0"))
        if "points_awarded" not in contest_columns:
            conn.execute(text("ALTER TABLE contests ADD COLUMN points_awarded BOOLEAN DEFAULT 0"))

    async def upsert_user(self, telegram_id: int, username: str | None) -> bool:
        async with self.sessions() as s:
            user = await s.scalar(select(User).where(User.telegram_id == telegram_id))
            if user is None:
                s.add(User(telegram_id=telegram_id, username=username))
                created = True
            else:
                user.username = username
                created = False
            await s.commit()
            return created

    async def update_streak(self, telegram_id: int) -> int:
        today = datetime.now(UTC).date()
        async with self.sessions() as s:
            user = await s.scalar(select(User).where(User.telegram_id == telegram_id))
            if not user:
                return 0
            previous = user.last_active_date.date() if user.last_active_date else None
            if previous == today:
                return user.streak
            user.streak = user.streak + 1 if previous and (today - previous).days == 1 else 1
            user.last_active_date = datetime.combine(today, datetime.min.time(), tzinfo=UTC)
            await s.commit()
            return user.streak

    async def is_user_blocked(self, telegram_id: int) -> bool:
        async with self.sessions() as s:
            user = await s.scalar(select(User).where(User.telegram_id == telegram_id))
            return bool(user and user.blocked)

    async def set_user_blocked(self, telegram_id: int, blocked: bool):
        async with self.sessions() as s:
            user = await s.scalar(select(User).where(User.telegram_id == telegram_id))
            if user:
                user.blocked = blocked
                await s.commit()

    async def set_notifications_enabled(self, telegram_id: int, enabled: bool):
        async with self.sessions() as s:
            user = await s.scalar(select(User).where(User.telegram_id == telegram_id))
            if user:
                user.notifications_enabled = enabled
                await s.commit()

    async def notifications_enabled(self, telegram_id: int) -> bool:
        async with self.sessions() as s:
            user = await s.scalar(select(User).where(User.telegram_id == telegram_id))
            return bool(user and user.notifications_enabled)

    async def register_referral(self, referrer_id: int, referred_id: int) -> bool:
        if referrer_id == referred_id:
            return False
        async with self.sessions() as s:
            values = {"referrer_id": referrer_id, "referred_id": referred_id}
            dialect = s.get_bind().dialect.name
            if dialect == "postgresql":
                statement = pg_insert(Referral).values(**values).on_conflict_do_nothing(
                    index_elements=[Referral.referred_id]
                )
            elif dialect == "sqlite":
                statement = sqlite_insert(Referral).values(**values).on_conflict_do_nothing(
                    index_elements=[Referral.referred_id]
                )
            else:
                raise RuntimeError(f"Unsupported database dialect: {dialect}")
            result = await s.execute(statement)
            await s.commit()
            return result.rowcount == 1

    async def qualify_referral_for_action(self, referred_id: int) -> bool:
        async with self.sessions() as session:
            async with session.begin():
                return await qualify_referral_for_action(
                    session,
                    referred_id,
                    channel_member=True,
                )

    async def set_language(self, telegram_id: int, lang: str):
        async with self.sessions() as s:
            user = await s.scalar(select(User).where(User.telegram_id == telegram_id))
            if user:
                user.language = lang
                await s.commit()

    async def get_language(self, telegram_id: int) -> str:
        async with self.sessions() as s:
            user = await s.scalar(select(User).where(User.telegram_id == telegram_id))
            return user.language if user else "uz"

    async def add_story(self, telegram_id: int, category: str, content_type: str, text: str | None, file_id: str | None, caption: str | None, contest_id: int | None = None, content_hash: str | None = None) -> int:
        async with self.sessions() as s:
            story = Story(
                telegram_id=telegram_id,
                category=category,
                content_type=content_type,
                text=text,
                file_id=file_id,
                caption=caption,
                contest_id=contest_id,
                content_hash=content_hash,
            )
            s.add(story)
            await s.commit()
            await s.refresh(story)
            return story.id

    async def get_user_stories(self, telegram_id: int):
        async with self.sessions() as s:
            result = await s.scalars(select(Story).where(Story.telegram_id == telegram_id).order_by(Story.id.desc()).limit(10))
            return list(result)

    async def get_story(self, story_id: int):
        async with self.sessions() as s:
            return await s.get(Story, story_id)

    async def has_duplicate_story(self, content_hash: str) -> bool:
        async with self.sessions() as s:
            return await s.scalar(
                select(Story.id).where(Story.content_hash == content_hash).limit(1)
            ) is not None

    async def claim_story(self, story_id: int) -> bool:
        async with self.sessions() as s:
            result = await s.execute(
                update(Story)
                .where(Story.id == story_id, Story.status == "pending")
                .values(status="processing")
            )
            await s.commit()
            return result.rowcount == 1

    async def queue_story_publication(
        self,
        story_id: int,
        admin_id: int,
        destination: str = "both",
    ) -> bool:
        idempotency_key = f"publish-story-{story_id}"
        payload = json.dumps(
            {
                "story_id": story_id,
                "admin_id": admin_id,
                "destination": destination,
            },
            separators=(",", ":"),
        )
        now = datetime.now(UTC)
        async with self.sessions() as s:
            async with s.begin():
                result = await s.execute(
                    update(Story)
                    .where(Story.id == story_id, Story.status == "pending")
                    .values(status="processing")
                )
                if result.rowcount != 1:
                    return False
                owner_telegram_id = await s.scalar(
                    select(Story.telegram_id).where(Story.id == story_id)
                )
                if owner_telegram_id is None:
                    raise RuntimeError(f"Story {story_id} disappeared during approval")
                s.add(
                    ModerationAction(
                        story_id=story_id,
                        admin_id=admin_id,
                        action="approve",
                    )
                )
                notification = await s.scalar(
                    select(Notification).where(
                        Notification.idempotency_key == idempotency_key
                    )
                )
                if notification is None:
                    s.add(
                        Notification(
                            telegram_id=owner_telegram_id,
                            kind="publish_story",
                            payload=payload,
                            idempotency_key=idempotency_key,
                        )
                    )
                else:
                    notification.telegram_id = owner_telegram_id
                    notification.kind = "publish_story"
                    notification.payload = payload
                    notification.delivered = False
                    notification.status = "pending"
                    notification.attempts = 0
                    notification.available_at = now
                    notification.locked_at = None
        return True

    async def recover_orphaned_processing_stories(
        self, stale_after_seconds: int = 300
    ) -> int:
        cutoff = datetime.now(UTC) - timedelta(seconds=stale_after_seconds)
        publication_key = "publish-story-" + cast(Story.id, String)
        async with self.sessions() as s:
            result = await s.execute(
                update(Story)
                .where(
                    Story.status == "processing",
                    Story.created_at <= cutoff,
                    ~exists(
                        select(Notification.id).where(
                            Notification.idempotency_key == publication_key
                        )
                    ),
                )
                .values(status="pending")
            )
            await s.commit()
            return result.rowcount or 0

    async def set_story_status(
        self,
        story_id: int,
        status: str,
        channel_message_id: int | None = None,
        reason: str | None = None,
        publication_destination: str | None = None,
    ):
        async with self.sessions() as s:
            story = await s.get(Story, story_id)
            if story:
                story.status = status
                story.channel_message_id = channel_message_id
                story.rejected_reason = reason
                if publication_destination is not None:
                    story.publication_destination = publication_destination
                await s.commit()

    async def record_moderation(self, story_id: int, admin_id: int, action: str, reason: str | None = None):
        async with self.sessions() as s:
            s.add(ModerationAction(story_id=story_id, admin_id=admin_id, action=action, reason=reason))
            await s.commit()

    async def pending_stories(self):
        async with self.sessions() as s:
            result = await s.scalars(select(Story).where(Story.status == "pending").order_by(Story.id.asc()).limit(30))
            return list(result)

    async def count_recent_stories(self, telegram_id: int, seconds: int) -> int:
        cutoff = datetime.now(UTC) - timedelta(seconds=seconds)
        async with self.sessions() as s:
            return await s.scalar(
                select(func.count(Story.id)).where(
                    Story.telegram_id == telegram_id,
                    Story.created_at >= cutoff,
                )
            ) or 0

    async def count_today_stories(self, telegram_id: int) -> int:
        cutoff = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        async with self.sessions() as s:
            return await s.scalar(
                select(func.count(Story.id)).where(
                    Story.telegram_id == telegram_id,
                    Story.created_at >= cutoff,
                )
            ) or 0

    async def get_active_contest(self):
        async with self.sessions() as s:
            return await s.scalar(
                select(Contest).where(Contest.is_active == True).order_by(Contest.id.desc()).limit(1)
            )

    async def start_contest(self, title: str, created_by: int, starts_at: datetime | None = None, ends_at: datetime | None = None, prize_pool: int = 0):
        async with self.sessions() as s:
            active = await s.scalar(
                select(Contest).where(Contest.is_active == True).order_by(Contest.id.desc()).limit(1)
            )
            if active:
                return active
            contest = Contest(
                title=title,
                created_by=created_by,
                starts_at=starts_at,
                ends_at=ends_at,
                prize_pool=prize_pool,
                status="scheduled" if starts_at and starts_at > datetime.now(UTC) else "active",
                is_active=not (starts_at and starts_at > datetime.now(UTC)),
            )
            s.add(contest)
            await s.commit()
            await s.refresh(contest)
            return contest

    async def schedule_contest(self, title: str, created_by: int, starts_at: datetime, ends_at: datetime, prize_pool: int = 0):
        if ends_at <= starts_at:
            raise ValueError("Contest end time must be after start time")
        async with self.sessions() as s:
            existing = await s.scalar(
                select(Contest).where(Contest.status.in_(("active", "scheduled"))).order_by(Contest.id.desc()).limit(1)
            )
            if existing:
                return None
            contest = Contest(
                title=title,
                created_by=created_by,
                starts_at=starts_at,
                ends_at=ends_at,
                prize_pool=prize_pool,
                status="scheduled" if starts_at > datetime.now(UTC) else "active",
                is_active=starts_at <= datetime.now(UTC),
            )
            s.add(contest)
            await s.commit()
            await s.refresh(contest)
            return contest

    async def end_contest(self):
        async with self.sessions() as s:
            contest = await s.scalar(
                select(Contest).where(Contest.is_active == True).order_by(Contest.id.desc()).limit(1)
            )
            if not contest:
                return None
            contest.is_active = False
            contest.status = "ended"
            contest.ended_at = datetime.now(UTC)
            await s.commit()
            await self.award_contest_points(contest.id)
            return contest

    async def award_contest_points(self, contest_id: int):
        async with self.sessions() as s:
            contest = await s.get(Contest, contest_id)
            if not contest or contest.points_awarded:
                return []
            score = func.sum(
                case(
                    (Reaction.id.is_(None), 0),
                    (Reaction.kind == "sad", -1),
                    else_=1,
                )
            ).label("score")
            rows = (
                await s.execute(
                    select(Story, score)
                    .outerjoin(Reaction, Reaction.story_id == Story.id)
                    .where(
                        Story.status == "approved",
                        Story.contest_id == contest_id,
                    )
                    .group_by(Story.id)
                    .order_by(score.desc(), Story.id.asc())
                )
            ).all()
            scored = [
                (story, int(story_score))
                for story, story_score in rows
                if int(story_score) >= MINIMUM_CONTEST_SCORE
            ]
            awards = [(story.telegram_id, points) for (story, _), points in zip(scored[:3], (100, 50, 25))]
            for telegram_id, points in awards:
                user = await s.scalar(select(User).where(User.telegram_id == telegram_id))
                if user:
                    user.contest_points += points
            contest.points_awarded = True
            await s.commit()
            return awards

    async def activate_scheduled_contests(self):
        now = datetime.now(UTC)
        async with self.sessions() as s:
            contests = (await s.scalars(
                select(Contest).where(Contest.status == "scheduled", Contest.starts_at <= now)
            )).all()
            for contest in contests:
                contest.status = "active"
                contest.is_active = True
            await s.commit()
            return contests

    async def end_expired_contests(self):
        now = datetime.now(UTC)
        async with self.sessions() as s:
            contests = (await s.scalars(
                select(Contest).where(Contest.status == "active", Contest.ends_at <= now)
            )).all()
            for contest in contests:
                contest.status = "ended"
                contest.is_active = False
                contest.ended_at = now
            await s.commit()
            return contests

    async def set_vote(self, story_id: int, telegram_id: int, value: int):
        async with self.sessions() as s:
            async with s.begin():
                user = await s.scalar(
                    select(User).where(User.telegram_id == telegram_id)
                )
                if user is None:
                    raise RuntimeError(
                        f"Telegram user {telegram_id} must be registered before voting"
                    )
                existing = await s.scalar(
                    select(Reaction).where(
                        Reaction.story_id == story_id,
                        Reaction.user_id == user.id,
                    )
                )
                score_expression = func.coalesce(
                    func.sum(
                        case(
                            (Reaction.id.is_(None), 0),
                            (Reaction.kind == "sad", -1),
                            else_=1,
                        )
                    ),
                    0,
                )
                if existing is not None:
                    score = await s.scalar(
                        select(score_expression).where(
                            Reaction.story_id == story_id
                        )
                    )
                    existing_value = -1 if existing.kind == "sad" else 1
                    return (
                        int(score or 0),
                        existing_value,
                        False,
                        existing.suspicious,
                    )

                window_start = datetime.now(UTC) - SUSPICIOUS_ACTIVITY_WINDOW
                recent_count = await s.scalar(
                    select(func.count(Reaction.id)).where(
                        Reaction.user_id == user.id,
                        Reaction.created_at >= window_start,
                    )
                )
                suspicious = (recent_count or 0) + 1 >= SUSPICIOUS_ACTIVITY_THRESHOLD
                reaction = Reaction(
                    story_id=story_id,
                    user_id=user.id,
                    kind="sad" if value < 0 else "like",
                    suspicious=suspicious,
                )
                try:
                    async with s.begin_nested():
                        s.add(reaction)
                        await s.flush()
                except IntegrityError:
                    existing = await s.scalar(
                        select(Reaction).where(
                            Reaction.story_id == story_id,
                            Reaction.user_id == user.id,
                        )
                    )
                    if existing is None:
                        raise
                    score = await s.scalar(
                        select(score_expression).where(
                            Reaction.story_id == story_id
                        )
                    )
                    return (
                        int(score or 0),
                        -1 if existing.kind == "sad" else 1,
                        False,
                        existing.suspicious,
                    )
                if suspicious and self.settings is not None:
                    await queue_suspicious_vote_alerts(
                        s,
                        self.settings.admin_ids,
                        vote_id=reaction.id,
                        source="bot",
                        voter_id=telegram_id,
                        recent_count=int(recent_count or 0) + 1,
                    )
                score = await s.scalar(
                    select(score_expression).where(Reaction.story_id == story_id)
                )
                return int(score or 0), value, True, suspicious

    async def get_vote_summary(self, story_id: int):
        async with self.sessions() as s:
            score = await s.scalar(
                select(
                    func.coalesce(
                        func.sum(case((Reaction.kind == "sad", -1), else_=1)),
                        0,
                    )
                ).where(Reaction.story_id == story_id)
            )
            count = await s.scalar(
                select(func.count(Reaction.id)).where(Reaction.story_id == story_id)
            )
            return int(score or 0), int(count or 0)

    async def get_user_profile(self, telegram_id: int):
        async with self.sessions() as s:
            user = await s.scalar(select(User).where(User.telegram_id == telegram_id))
            total = await s.scalar(select(func.count(Story.id)).where(Story.telegram_id == telegram_id)) or 0
            approved = await s.scalar(
                select(func.count(Story.id)).where(Story.telegram_id == telegram_id, Story.status == "approved")
            ) or 0
            pending = await s.scalar(
                select(func.count(Story.id)).where(Story.telegram_id == telegram_id, Story.status == "pending")
            ) or 0
            rejected = await s.scalar(
                select(func.count(Story.id)).where(Story.telegram_id == telegram_id, Story.status == "rejected")
            ) or 0
            score = await s.scalar(
                select(
                    func.coalesce(
                        func.sum(case((Reaction.kind == "sad", -1), else_=1)),
                        0,
                    )
                )
                .select_from(Reaction)
                .join(Story, Story.id == Reaction.story_id)
                .where(Story.telegram_id == telegram_id)
            ) or 0
            referrals = await s.scalar(
                select(func.count(Referral.id)).where(Referral.referrer_id == telegram_id)
            ) or 0
            referral_points = int(user.referral_points if user else 0)
            contest_points = int(user.contest_points if user else 0)
            return {
                "total": int(total),
                "approved": int(approved),
                "pending": int(pending),
                "rejected": int(rejected),
                "score": int(score),
                "referrals": int(referrals),
                "referral_points": referral_points,
                "contest_points": contest_points,
                "total_points": referral_points + contest_points,
                "streak": int(user.streak if user else 0),
            }

    async def get_admin_stats(self):
        async with self.sessions() as s:
            pending = await s.scalar(select(func.count(Story.id)).where(Story.status == "pending")) or 0
            approved = await s.scalar(select(func.count(Story.id)).where(Story.status == "approved")) or 0
            rejected = await s.scalar(select(func.count(Story.id)).where(Story.status == "rejected")) or 0
            users = await s.scalar(select(func.count(User.id))) or 0
            blocked = await s.scalar(select(func.count(User.id)).where(User.blocked == True)) or 0
            referrals = await s.scalar(select(func.count(Referral.id))) or 0
            return {
                "pending": int(pending),
                "approved": int(approved),
                "rejected": int(rejected),
                "users": int(users),
                "blocked": int(blocked),
                "referrals": int(referrals),
            }

    async def queue_notification(
        self,
        telegram_id: int,
        kind: str,
        payload: str,
        idempotency_key: str | None = None,
    ):
        async with self.sessions() as s:
            user = await s.scalar(select(User).where(User.telegram_id == telegram_id))
            if user and not user.notifications_enabled:
                return False
            values = {
                "telegram_id": telegram_id,
                "kind": kind,
                "payload": payload,
                "idempotency_key": idempotency_key,
            }
            if idempotency_key is None:
                s.add(Notification(**values))
            elif s.get_bind().dialect.name == "postgresql":
                await s.execute(
                    pg_insert(Notification)
                    .values(**values)
                    .on_conflict_do_nothing(index_elements=[Notification.idempotency_key])
                )
            elif s.get_bind().dialect.name == "sqlite":
                await s.execute(
                    sqlite_insert(Notification)
                    .values(**values)
                    .on_conflict_do_nothing(index_elements=[Notification.idempotency_key])
                )
            else:
                raise RuntimeError(
                    f"Unsupported database dialect: {s.get_bind().dialect.name}"
                )
            await s.commit()
            return True

    async def queue_broadcast(
        self,
        kind: str,
        payload: str,
        idempotency_key: str | None = None,
    ) -> int:
        async with self.sessions() as s:
            user_ids = (
                await s.scalars(
                    select(User.telegram_id).where(User.notifications_enabled == True)
                )
            ).all()
            values = [
                {
                    "telegram_id": telegram_id,
                    "kind": kind,
                    "payload": payload,
                    "idempotency_key": (
                        f"{idempotency_key}:{telegram_id}" if idempotency_key else None
                    ),
                }
                for telegram_id in user_ids
            ]
            if idempotency_key is None:
                s.add_all(Notification(**value) for value in values)
            elif values and s.get_bind().dialect.name == "postgresql":
                await s.execute(
                    pg_insert(Notification)
                    .values(values)
                    .on_conflict_do_nothing(index_elements=[Notification.idempotency_key])
                )
            elif values and s.get_bind().dialect.name == "sqlite":
                await s.execute(
                    sqlite_insert(Notification)
                    .values(values)
                    .on_conflict_do_nothing(index_elements=[Notification.idempotency_key])
                )
            elif values:
                raise RuntimeError(
                    f"Unsupported database dialect: {s.get_bind().dialect.name}"
                )
            await s.commit()
            return len(user_ids)

    async def get_pending_notifications(self, limit: int = 50):
        async with self.sessions() as s:
            result = await s.scalars(
                select(Notification).where(Notification.delivered == False).order_by(Notification.id.asc()).limit(limit)
            )
            return list(result)

    async def mark_notification_delivered(self, notification_id: int):
        async with self.sessions() as s:
            notification = await s.get(Notification, notification_id)
            if notification:
                notification.delivered = True
                await s.commit()

    async def get_moderation_history(self, limit: int = 20):
        async with self.sessions() as s:
            result = await s.scalars(
                select(ModerationAction).order_by(ModerationAction.id.desc()).limit(limit)
            )
            return list(result)

    async def get_leaderboard(self, limit: int = 10, contest_id: int | None = None):
        async with self.sessions() as s:
            score = func.sum(
                case(
                    (Reaction.id.is_(None), 0),
                    (Reaction.kind == "sad", -1),
                    else_=1,
                )
            ).label("score")
            query = (
                select(Story, score)
                .outerjoin(Reaction, Reaction.story_id == Story.id)
                .where(Story.status == "approved")
                .group_by(Story.id)
                .order_by(score.desc(), Story.id.asc())
            )
            if contest_id is not None:
                query = query.where(Story.contest_id == contest_id)
            rows = (await s.execute(query.limit(limit))).all()
            return [(story, int(story_score)) for story, story_score in rows]

    async def close(self):
        await self.engine.dispose()
