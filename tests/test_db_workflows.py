from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.config import Settings
from app.db import Database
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


@pytest.fixture
async def database(tmp_path) -> Database:
    url = f"sqlite+aiosqlite:///{(tmp_path / 'workflows.db').as_posix()}"
    db = Database(url)
    db.settings = Settings(bot_token="test-token", admin_ids={123})
    async with db.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield db
    await db.close()


@pytest.mark.asyncio
async def test_story_approval_queue_is_atomic_and_idempotent(database: Database) -> None:
    async with database.sessions() as session:
        async with session.begin():
            user = User(telegram_id=42, username="author")
            session.add(user)
            await session.flush()
            story = Story(
                telegram_id=user.telegram_id,
                author_id=user.id,
                title="A story",
                body="Story body",
                text="Story body",
                category="real",
                language="uz",
                content_type="text",
                status="pending",
            )
            session.add(story)
            await session.flush()
            story_id = story.id

    assert await database.queue_story_publication(story_id, 123) is True
    assert await database.queue_story_publication(story_id, 123) is False
    async with database.sessions() as session:
        story = await session.get(Story, story_id)
        job = await session.scalar(
            select(Notification).where(
                Notification.idempotency_key == f"publish-story-{story_id}"
            )
        )
        action_count = await session.scalar(
            select(func.count(ModerationAction.id)).where(
                ModerationAction.story_id == story_id
            )
        )
        assert story is not None
        assert story.status == "processing"
        assert job is not None
        assert job.kind == "publish_story"
        assert action_count == 1


@pytest.mark.asyncio
async def test_recovery_resets_only_orphaned_processing_stories(
    database: Database,
) -> None:
    async with database.sessions() as session:
        async with session.begin():
            orphan = Story(
                telegram_id=42,
                title="Orphan",
                body="Story",
                text="Story",
                category="real",
                language="uz",
                content_type="text",
                status="processing",
                created_at=datetime.now(UTC) - timedelta(hours=1),
            )
            active = Story(
                telegram_id=43,
                title="Queued",
                body="Story",
                text="Story",
                category="real",
                language="uz",
                content_type="text",
                status="processing",
                created_at=datetime.now(UTC) - timedelta(hours=1),
            )
            session.add_all((orphan, active))
            await session.flush()
            orphan_id = orphan.id
            active_id = active.id
            session.add(
                Notification(
                    telegram_id=43,
                    kind="publish_story",
                    payload=f'{{"story_id":{active_id},"admin_id":123}}',
                    idempotency_key=f"publish-story-{active_id}",
                )
            )

    assert await database.recover_orphaned_processing_stories() == 1
    async with database.sessions() as session:
        orphan = await session.get(Story, orphan_id)
        active = await session.get(Story, active_id)
        assert orphan is not None and orphan.status == "pending"
        assert active is not None and active.status == "processing"


@pytest.mark.asyncio
async def test_referral_award_waits_for_membership_and_a_qualifying_action(
    database: Database,
) -> None:
    async with database.sessions() as session:
        async with session.begin():
            referrer = User(telegram_id=100, username="referrer")
            invited = User(telegram_id=200, username="invited")
            session.add_all((referrer, invited))

    assert await database.register_referral(100, 200) is True
    async with database.sessions() as session:
        async with session.begin():
            referrer = await session.scalar(
                select(User).where(User.telegram_id == 100)
            )
            referral = await session.scalar(
                select(Referral).where(Referral.referred_id == 200)
            )
            assert referrer is not None and referrer.referral_points == 0
            assert referral is not None and referral.qualified is False
            assert (
                await qualify_referral_for_action(
                    session,
                    200,
                    channel_member=False,
                )
                is False
            )

    assert await database.qualify_referral_for_action(200) is True
    assert await database.qualify_referral_for_action(200) is False
    async with database.sessions() as session:
        referrer = await session.scalar(
            select(User).where(User.telegram_id == 100)
        )
        referral = await session.scalar(
            select(Referral).where(Referral.referred_id == 200)
        )
        notifications = await session.scalar(
            select(func.count(Notification.id)).where(
                Notification.idempotency_key == "referral-qualified-200"
            )
        )
        assert referrer is not None and referrer.referral_points == 5
        assert referral is not None and referral.qualified is True
        assert referral.qualified_at is not None
        assert notifications == 1


@pytest.mark.asyncio
async def test_bot_votes_are_single_use_and_flag_high_velocity_activity(
    database: Database,
) -> None:
    story_ids = []
    async with database.sessions() as session:
        async with session.begin():
            session.add(User(telegram_id=300, username="voter"))
            for index in range(5):
                story = Story(
                    telegram_id=900 + index,
                    title=f"Story {index}",
                    body="Story body",
                    text="Story body",
                    category="real",
                    language="uz",
                    content_type="text",
                    status="approved",
                )
                session.add(story)
            await session.flush()
            story_ids = list(
                await session.scalars(
                    select(Story.id).where(Story.telegram_id >= 900).order_by(Story.id)
                )
            )

    results = [
        await database.set_vote(story_id, 300, 1)
        for story_id in story_ids
    ]
    assert [result[2] for result in results] == [True, True, True, True, True]
    assert [result[3] for result in results] == [False, False, False, False, True]
    duplicate = await database.set_vote(story_ids[0], 300, -1)
    assert duplicate[2] is False
    assert duplicate[1] == 1
    async with database.sessions() as session:
        flagged = await session.scalar(
            select(Reaction).join(User).where(
                Reaction.story_id == story_ids[-1],
                User.telegram_id == 300,
            )
        )
        alerts = await session.scalar(
            select(func.count(Notification.id)).where(
                Notification.kind == "suspicious_vote"
            )
        )
        assert (
            flagged is not None
            and flagged.suspicious is True
            and flagged.kind == "like"
        )
        assert alerts == 1


@pytest.mark.asyncio
async def test_contest_rewards_require_three_reactions(database: Database) -> None:
    async with database.sessions() as session:
        async with session.begin():
            contest = Contest(
                title="Three votes",
                created_by=1,
                status="ended",
                is_active=False,
            )
            authors = [User(telegram_id=500 + index) for index in range(3)]
            session.add_all([contest, *authors])
            await session.flush()
            stories = [
                Story(
                    telegram_id=author.telegram_id,
                    author_id=author.id,
                    title=f"Contest story {index}",
                    body="Story body",
                    text="Story body",
                    category="real",
                    language="uz",
                    content_type="text",
                    status="approved",
                    contest_id=contest.id,
                )
                for index, author in enumerate(authors)
            ]
            session.add_all(stories)
            await session.flush()
            for index, story in enumerate(stories):
                for user_index in range(index + 2):
                    voter = User(telegram_id=700 + index * 10 + user_index)
                    session.add(voter)
                    await session.flush()
                    session.add(
                        Reaction(
                            story_id=story.id,
                            user_id=voter.id,
                            kind="like",
                        )
                    )
            contest_id = contest.id

    awards = await database.award_contest_points(contest_id)
    assert awards == [(502, 100), (501, 50)]
    async with database.sessions() as session:
        authors = list(
            await session.scalars(select(User).where(User.telegram_id.between(500, 502)))
        )
        assert sorted(user.contest_points for user in authors) == [0, 50, 100]
