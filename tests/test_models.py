from sqlalchemy import create_engine, inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import Database
from app.models import Base, Reaction, Story, User


def test_mini_app_models_and_query_indexes_are_registered() -> None:
    expected_tables = {
        "users",
        "stories",
        "contests",
        "reactions",
        "follows",
        "bookmarks",
        "notifications",
        "moderation_actions",
    }
    assert expected_tables <= set(Base.metadata.tables)
    assert "author_id" in Story.__table__.c
    assert "body" in Story.__table__.c
    assert "views" in Story.__table__.c
    assert "ix_stories_feed" in {
        index.name for index in Story.__table__.indexes
    }


def test_reaction_unique_constraint_prevents_multiple_reactions_per_user() -> None:
    engine = create_engine("sqlite://")
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            user = User(telegram_id=101)
            author = User(telegram_id=102)
            session.add_all((user, author))
            session.flush()
            story = Story(
                telegram_id=102,
                author_id=author.id,
                title="Title",
                body="Story body",
                category="real",
                language="en",
                anonymous=False,
                content_type="text",
            )
            session.add(story)
            session.flush()
            session.add(Reaction(story_id=story.id, user_id=user.id, kind="like"))
            session.commit()
            session.add(Reaction(story_id=story.id, user_id=user.id, kind="wow"))
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
            else:
                raise AssertionError("A user was allowed to react twice")
        assert inspect(engine).has_table("bookmarks")
    finally:
        engine.dispose()


async def test_local_async_database_enforces_foreign_keys() -> None:
    database = Database("sqlite+aiosqlite://")
    try:
        await database.init()
        async with database.sessions() as session:
            session.add(
                Story(
                    telegram_id=101,
                    author_id=999,
                    category="real",
                    content_type="text",
                )
            )
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
            else:
                raise AssertionError("SQLite accepted a story with a missing author")
    finally:
        await database.close()
