import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from typing import Annotated, Literal, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import (
    case,
    delete,
    extract,
    func,
    false,
    or_,
    select,
    true,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.sql.dml import Insert
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.selectable import Subquery

from app.auth import TelegramWebAppUser
from app.bot_runtime import ChannelMembershipUnavailable
from app.config import Settings, load_settings
from app.models import (
    Bookmark,
    Contest,
    Follow,
    ModerationAction,
    Notification,
    Reaction,
    Referral,
    Story,
    User,
    Vote,
)
from app.moderation import is_moderation_blocked
from app.pagination import InvalidCursor, StoryCursor, decode_cursor, encode_cursor
from app.referrals import qualify_referral_for_action
from app.schemas import (
    ContestCreate,
    ContestRead,
    LeaderboardEntry,
    ModerateStory,
    ReactionCreate,
    StoryCategory,
    StoryCreate,
    StoryLanguage,
    StoryPage,
    StoryRead,
    StoryStatus,
    StoryUpdate,
    UserProfile,
    UserProfileUpdate,
    UserSummary,
)
from app.votes import (
    SUSPICIOUS_ACTIVITY_THRESHOLD,
    SUSPICIOUS_ACTIVITY_WINDOW,
    queue_suspicious_vote_alerts,
)

router = APIRouter()
logger = logging.getLogger(__name__)

async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    session_factory = cast(
        async_sessionmaker[AsyncSession] | None,
        request.app.state.session_factory,
    )
    if session_factory is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database is not ready",
        )
    async with session_factory() as session:
        async with session.begin():
            yield session


DbSession = Annotated[AsyncSession, Depends(get_db_session)]


async def get_current_user(request: Request, session: DbSession) -> User:
    telegram_user = cast(TelegramWebAppUser, request.state.telegram_user)
    language_code = (telegram_user.language_code or "uz").lower()[:2]
    language = language_code if language_code in {"uz", "ru", "en"} else "uz"
    values = {
        "telegram_id": telegram_user.id,
        "username": telegram_user.username,
        "language": language,
    }
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        statement: Insert = pg_insert(User).values(**values).on_conflict_do_nothing(
            index_elements=[User.telegram_id]
        )
    elif dialect == "sqlite":
        statement = sqlite_insert(User).values(**values).on_conflict_do_nothing(
            index_elements=[User.telegram_id]
        )
    else:
        raise RuntimeError(f"Unsupported database dialect: {dialect}")
    await session.execute(statement)

    user = await session.scalar(select(User).where(User.telegram_id == telegram_user.id))
    if user is None:
        raise RuntimeError("Authenticated Telegram user could not be persisted")
    user.username = telegram_user.username
    user.language = language
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


async def get_optional_user(request: Request, session: DbSession) -> User | None:
    if not hasattr(request.state, "telegram_user"):
        return None
    return await get_current_user(request, session)


OptionalCurrentUser = Annotated[User | None, Depends(get_optional_user)]


async def require_admin(request: Request, user: CurrentUser) -> User:
    settings = cast(Settings | None, request.app.state.settings)
    if settings is None:
        settings = load_settings()
    if user.telegram_id not in settings.admin_ids:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required")
    return user


AdminUser = Annotated[User, Depends(require_admin)]


async def _channel_member(request: Request, user: User) -> None:
    verifier = cast(
        Callable[[int], Awaitable[bool]] | None,
        request.app.state.channel_membership_verifier,
    )
    if verifier is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Voting is temporarily unavailable",
        )
    if not await verifier(user.telegram_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Join the channel before voting",
        )


async def _qualify_referral_after_action(
    request: Request,
    session: AsyncSession,
    user: User,
    *,
    channel_member: bool = False,
) -> None:
    has_pending_referral = await session.scalar(
        select(Referral.id).where(
            Referral.referred_id == user.telegram_id,
            Referral.qualified.is_(False),
        )
    )
    if has_pending_referral is None:
        return
    if not channel_member:
        verifier = cast(
            Callable[[int], Awaitable[bool]] | None,
            request.app.state.channel_membership_verifier,
        )
        if verifier is None:
            return
        try:
            channel_member = await verifier(user.telegram_id)
        except ChannelMembershipUnavailable:
            logger.exception(
                "Could not verify referral subscription for Telegram user %s",
                user.telegram_id,
            )
            return
    await qualify_referral_for_action(
        session,
        user.telegram_id,
        channel_member=channel_member,
    )


def _reaction_counts() -> Subquery:
    return (
        select(
            Reaction.story_id.label("story_id"),
            func.sum(case((Reaction.kind == "like", 1), else_=0)).label("likes"),
            func.sum(case((Reaction.kind == "laugh", 1), else_=0)).label("laughs"),
            func.sum(case((Reaction.kind == "wow", 1), else_=0)).label("wows"),
            func.sum(case((Reaction.kind == "sad", 1), else_=0)).label("sads"),
        )
        .group_by(Reaction.story_id)
        .subquery()
    )


def _reaction_total(
    likes: ColumnElement[int],
    laughs: ColumnElement[int],
    wows: ColumnElement[int],
    sads: ColumnElement[int],
) -> ColumnElement[int]:
    return (
        func.coalesce(likes, 0)
        + func.coalesce(laughs, 0)
        + func.coalesce(wows, 0)
        + func.coalesce(sads, 0)
    )


def _popular_score(
    session: AsyncSession,
    total: ColumnElement[int],
    as_of: datetime,
) -> ColumnElement[float]:
    dialect = session.get_bind().dialect.name
    age_seconds: ColumnElement[float]
    if dialect == "sqlite":
        age_seconds = cast(
            ColumnElement[float],
            func.max(
                0,
                func.strftime("%s", as_of) - func.strftime("%s", Story.created_at),
            ),
        )
    else:
        age_seconds = cast(
            ColumnElement[float],
            func.greatest(0, extract("epoch", as_of - Story.created_at)),
        )
    return cast(
        ColumnElement[float],
        (total + 1.0) / (age_seconds / 3600.0 + 2.0),
    )


def _read_story(
    story: Story,
    username: str | None,
    likes: int = 0,
    laughs: int = 0,
    wows: int = 0,
    sads: int = 0,
) -> StoryRead:
    return StoryRead(
        id=story.id,
        title=story.title,
        body=story.body if story.body is not None else story.text,
        category=story.category,
        language=story.language,
        anonymous=story.anonymous,
        status=cast(StoryStatus, story.status),
        reject_reason=story.reject_reason,
        views=story.views,
        created_at=story.created_at,
        author_username=None
        if story.anonymous
        else story.author_name or username,
        reactions={
            "like": int(likes or 0),
            "laugh": int(laughs or 0),
            "wow": int(wows or 0),
            "sad": int(sads or 0),
        },
    )


def _encode_story_cursor(
    sort: str,
    story: Story,
    score: float | None = None,
    as_of: datetime | None = None,
) -> str:
    return encode_cursor(
        StoryCursor(
            sort=cast(Literal["new", "popular", "following"], sort),
            story_id=story.id,
            created_at=story.created_at if sort != "popular" else None,
            score=score,
            as_of=as_of,
        )
    )


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def _queue_story_review_cards(
    session: AsyncSession,
    settings: Settings,
    story: Story,
) -> None:
    payload = json.dumps(
        {
            "story_id": story.id,
            "title": story.title or "",
            "body": (story.body or story.text or "")[:3000],
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )
    keys = [
        f"story-review-{story.id}-admin-{admin_id}"
        for admin_id in settings.admin_ids
    ]
    existing = (
        await session.scalars(
            select(Notification).where(Notification.idempotency_key.in_(keys))
        )
    ).all()
    existing_by_key = {
        notification.idempotency_key: notification for notification in existing
    }
    for admin_id in settings.admin_ids:
        key = f"story-review-{story.id}-admin-{admin_id}"
        notification = existing_by_key.get(key)
        if notification is None:
            session.add(
                Notification(
                    telegram_id=admin_id,
                    kind="story_review",
                    payload=payload,
                    idempotency_key=key,
                )
            )
        else:
            notification.telegram_id = admin_id
            notification.kind = "story_review"
            notification.payload = payload
            notification.delivered = False
            notification.status = "pending"
            notification.attempts = 0
            notification.available_at = datetime.now(UTC)
            notification.locked_at = None


@router.get("/stories", response_model=StoryPage)
async def list_stories(
    session: DbSession,
    user: OptionalCurrentUser,
    sort: Literal["new", "popular", "following"] = "new",
    category: StoryCategory | None = None,
    language: StoryLanguage | None = None,
    search: str | None = Query(default=None, min_length=1, max_length=120),
    cursor: str | None = Query(default=None, max_length=512),
    limit: int = Query(default=20, ge=1, le=50),
) -> StoryPage:
    decoded_cursor = None
    if cursor:
        try:
            decoded_cursor = decode_cursor(cursor, sort)
        except InvalidCursor as exc:
            raise HTTPException(status_code=422, detail="Invalid page cursor") from exc
    as_of = (
        decoded_cursor.as_of
        if sort == "popular" and decoded_cursor is not None
        else datetime.now(UTC) if sort == "popular" else None
    )
    reaction_counts = _reaction_counts()
    likes = func.coalesce(reaction_counts.c.likes, 0)
    laughs = func.coalesce(reaction_counts.c.laughs, 0)
    wows = func.coalesce(reaction_counts.c.wows, 0)
    sads = func.coalesce(reaction_counts.c.sads, 0)
    total = _reaction_total(likes, laughs, wows, sads)
    score = (
        _popular_score(session, total, as_of)
        if as_of is not None
        else None
    )
    statement = (
        select(Story, User.username, likes, laughs, wows, sads)
        .outerjoin(User, Story.author_id == User.id)
        .outerjoin(reaction_counts, reaction_counts.c.story_id == Story.id)
        .where(Story.status == "approved")
        .where(
            or_(
                Story.publication_destination.is_(None),
                Story.publication_destination != "channel",
            )
        )
    )
    if score is not None:
        statement = statement.add_columns(score.label("popularity_score"))
    if category is not None:
        statement = statement.where(Story.category == category)
    if language is not None:
        statement = statement.where(Story.language == language)
    if search is not None:
        search_pattern = f"%{_escape_like(search)}%"
        statement = statement.where(
            or_(
                Story.title.ilike(search_pattern, escape="\\"),
                Story.body.ilike(search_pattern, escape="\\"),
                Story.text.ilike(search_pattern, escape="\\"),
            )
        )
    if sort == "following" and user is not None:
        followed_user_ids = select(Follow.followed_id).where(Follow.follower_id == user.id)
        statement = statement.where(Story.author_id.in_(followed_user_ids))
    elif sort == "following":
        statement = statement.where(false())

    if cursor:
        assert decoded_cursor is not None
        if sort == "popular":
            assert (
                score is not None
                and decoded_cursor.score is not None
                and as_of is not None
            )
            statement = statement.where(
                or_(
                    score < decoded_cursor.score,
                    (score == decoded_cursor.score) & (Story.id < decoded_cursor.story_id),
                )
            )
        else:
            assert decoded_cursor.created_at is not None
            statement = statement.where(
                or_(
                    Story.created_at < decoded_cursor.created_at,
                    (Story.created_at == decoded_cursor.created_at)
                    & (Story.id < decoded_cursor.story_id),
                )
            )

    if score is not None:
        statement = statement.order_by(score.desc(), Story.id.desc())
    else:
        statement = statement.order_by(Story.created_at.desc(), Story.id.desc())
    rows = (await session.execute(statement.limit(limit + 1))).all()
    has_more = len(rows) > limit
    page_rows = rows[:limit]
    items = [
        _read_story(row[0], row[1], row[2], row[3], row[4], row[5])
        for row in page_rows
    ]
    next_cursor = None
    if has_more and page_rows:
        last = page_rows[-1]
        next_cursor = _encode_story_cursor(
            sort,
            last[0],
            float(last[6]) if score is not None else None,
            as_of,
        )
    return StoryPage(items=items, next_cursor=next_cursor)


@router.get("/stories/{story_id}", response_model=StoryRead)
async def get_story(story_id: int, session: DbSession, user: CurrentUser) -> StoryRead:
    row = (
        await session.execute(
            select(Story, User.username)
            .outerjoin(User, Story.author_id == User.id)
            .where(
                Story.id == story_id,
                or_(Story.status == "approved", Story.author_id == user.id),
            )
        )
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Story not found")
    story, username = row
    if story.status == "approved" and story.author_id != user.id:
        await session.execute(
            update(Story).where(Story.id == story.id).values(views=Story.views + 1)
        )
        await session.refresh(story, attribute_names=["views"])
    counts = (
        await session.execute(
            select(Reaction.kind, func.count(Reaction.id))
            .where(Reaction.story_id == story.id)
            .group_by(Reaction.kind)
        )
    ).all()
    reaction_summary = {kind: int(count) for kind, count in counts}
    result = _read_story(story, username)
    result.reactions.update(reaction_summary)
    return result


@router.post("/stories", response_model=StoryRead, status_code=status.HTTP_201_CREATED)
async def create_story(
    body: StoryCreate,
    request: Request,
    session: DbSession,
    user: CurrentUser,
) -> StoryRead:
    settings = cast(Settings, request.app.state.settings)
    if is_moderation_blocked(
        f"{body.title}\n{body.body}",
        settings.blocked_words,
    ):
        raise HTTPException(
            status_code=422,
            detail={"code": "blocked_content"},
        )
    story = Story(
        telegram_id=user.telegram_id,
        author_id=user.id,
        title=body.title,
        author_name=None
        if body.anonymous
        else body.author_name or user.display_name,
        body=body.body,
        category=body.category,
        language=body.language,
        anonymous=body.anonymous,
        content_type="text",
        text=body.body,
        status="pending",
        author=user,
        contest_id=await session.scalar(
            select(Contest.id).where(Contest.status == "active", Contest.is_active.is_(True))
        ),
    )
    session.add(story)
    await session.flush()
    await _queue_story_review_cards(session, settings, story)
    await _qualify_referral_after_action(request, session, user)
    return _read_story(story, user.username)


@router.patch("/stories/{story_id}", response_model=StoryRead)
async def edit_story(
    story_id: int,
    body: StoryUpdate,
    request: Request,
    session: DbSession,
    user: CurrentUser,
) -> StoryRead:
    story = await session.scalar(select(Story).where(Story.id == story_id))
    if story is None or story.author_id != user.id:
        raise HTTPException(status_code=404, detail="Story not found")
    if story.status not in {"pending", "rejected"}:
        raise HTTPException(status_code=409, detail="Only unapproved stories can be edited")
    changes = body.model_dump(exclude_unset=True)
    settings = cast(Settings, request.app.state.settings)
    proposed_title = changes.get("title", story.title) or ""
    proposed_body = changes.get("body", story.body or story.text) or ""
    if is_moderation_blocked(
        f"{proposed_title}\n{proposed_body}",
        settings.blocked_words,
    ):
        raise HTTPException(
            status_code=422,
            detail={"code": "blocked_content"},
        )
    for field, value in changes.items():
        if field == "author_name":
            story.author_name = value
        elif value is not None:
            setattr(story, field, value)
    if story.anonymous:
        story.author_name = None
    if story.body is not None:
        story.text = story.body
    story.status = "pending"
    story.reject_reason = None
    await _queue_story_review_cards(session, settings, story)
    await session.flush()
    return _read_story(story, user.username)


@router.post("/stories/{story_id}/reactions", status_code=status.HTTP_201_CREATED)
async def add_reaction(
    story_id: int,
    body: ReactionCreate,
    request: Request,
    session: DbSession,
    user: CurrentUser,
) -> dict[str, int | str]:
    story = await session.get(Story, story_id)
    if story is None or story.status != "approved":
        raise HTTPException(status_code=404, detail="Story not found")
    if story.author_id == user.id:
        raise HTTPException(status_code=403, detail="You cannot react to your own story")
    await _channel_member(request, user)
    existing = await session.scalar(
        select(Reaction.id).where(
            Reaction.story_id == story_id,
            Reaction.user_id == user.id,
        )
    )
    if existing is not None:
        raise HTTPException(status_code=409, detail="You have already reacted to this story")
    try:
        async with session.begin_nested():
            reaction = Reaction(story_id=story_id, user_id=user.id, kind=body.kind)
            session.add(reaction)
            await session.flush()
    except IntegrityError as exc:
        raise HTTPException(
            status_code=409, detail="You have already reacted to this story"
        ) from exc
    window_start = datetime.now(UTC) - SUSPICIOUS_ACTIVITY_WINDOW
    recent_reaction_count = await session.scalar(
        select(func.count(Reaction.id)).where(
            Reaction.user_id == user.id,
            Reaction.created_at >= window_start,
        )
    )
    if (recent_reaction_count or 0) >= SUSPICIOUS_ACTIVITY_THRESHOLD:
        reaction.suspicious = True
        settings = cast(Settings, request.app.state.settings)
        await queue_suspicious_vote_alerts(
            session,
            settings.admin_ids,
            vote_id=reaction.id,
            source="reaction",
            voter_id=user.telegram_id,
            recent_count=int(recent_reaction_count or 0),
        )
    await _qualify_referral_after_action(
        request,
        session,
        user,
        channel_member=True,
    )
    return {"story_id": story_id, "kind": body.kind}


@router.put("/stories/{story_id}/bookmark", status_code=status.HTTP_204_NO_CONTENT)
async def bookmark_story(
    story_id: int, session: DbSession, user: CurrentUser
) -> Response:
    story = await session.scalar(
        select(Story.id).where(Story.id == story_id, Story.status == "approved")
    )
    if story is None:
        raise HTTPException(status_code=404, detail="Story not found")
    values = {"story_id": story_id, "user_id": user.id}
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        statement: Insert = pg_insert(Bookmark).values(**values).on_conflict_do_nothing(
            index_elements=[Bookmark.story_id, Bookmark.user_id]
        )
    elif dialect == "sqlite":
        statement = sqlite_insert(Bookmark).values(**values).on_conflict_do_nothing(
            index_elements=[Bookmark.story_id, Bookmark.user_id]
        )
    else:
        raise RuntimeError(f"Unsupported database dialect: {dialect}")
    await session.execute(statement)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/stories/{story_id}/bookmark", status_code=status.HTTP_204_NO_CONTENT)
async def remove_bookmark(
    story_id: int, session: DbSession, user: CurrentUser
) -> Response:
    await session.execute(
        delete(Bookmark).where(
            Bookmark.story_id == story_id,
            Bookmark.user_id == user.id,
        )
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/users/{target_id}/follow", status_code=status.HTTP_204_NO_CONTENT)
async def follow_user(
    target_id: int, session: DbSession, user: CurrentUser
) -> Response:
    if target_id == user.id:
        raise HTTPException(status_code=409, detail="You cannot follow yourself")
    target_exists = await session.scalar(select(User.id).where(User.id == target_id))
    if target_exists is None:
        raise HTTPException(status_code=404, detail="User not found")
    values = {"follower_id": user.id, "followed_id": target_id}
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        statement: Insert = pg_insert(Follow).values(**values).on_conflict_do_nothing(
            index_elements=[Follow.follower_id, Follow.followed_id]
        )
    elif dialect == "sqlite":
        statement = sqlite_insert(Follow).values(**values).on_conflict_do_nothing(
            index_elements=[Follow.follower_id, Follow.followed_id]
        )
    else:
        raise RuntimeError(f"Unsupported database dialect: {dialect}")
    await session.execute(statement)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/users/{target_id}/follow", status_code=status.HTTP_204_NO_CONTENT)
async def unfollow_user(
    target_id: int, session: DbSession, user: CurrentUser
) -> Response:
    await session.execute(
        delete(Follow).where(
            Follow.follower_id == user.id,
            Follow.followed_id == target_id,
        )
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/users/me", response_model=UserProfile)
async def user_profile(session: DbSession, user: CurrentUser) -> UserProfile:
    story_stats = (
        select(
            func.count(Story.id).label("story_count"),
            func.sum(case((Story.status == "approved", 1), else_=0)).label("approved"),
            func.sum(case((Story.status == "pending", 1), else_=0)).label("pending"),
            func.sum(case((Story.status == "rejected", 1), else_=0)).label("rejected"),
        )
        .where(Story.author_id == user.id)
        .subquery()
    )
    followers = (
        select(func.count(Follow.id))
        .where(Follow.followed_id == user.id)
        .scalar_subquery()
    )
    following = (
        select(func.count(Follow.id))
        .where(Follow.follower_id == user.id)
        .scalar_subquery()
    )
    reactions_received = (
        select(func.count(Reaction.id))
        .join(Story, Story.id == Reaction.story_id)
        .where(Story.author_id == user.id)
        .scalar_subquery()
    )
    row = (
        await session.execute(
            select(
                User.id,
                User.username,
                User.display_name,
                User.language,
                story_stats.c.story_count,
                story_stats.c.approved,
                story_stats.c.pending,
                story_stats.c.rejected,
                followers,
                following,
                reactions_received,
            )
            .outerjoin(story_stats, true())
            .where(User.id == user.id)
        )
    ).one()
    return UserProfile(
        id=row[0],
        username=row[1],
        display_name=row[2],
        language=row[3],
        story_count=int(row[4] or 0),
        approved_count=int(row[5] or 0),
        pending_count=int(row[6] or 0),
        rejected_count=int(row[7] or 0),
        followers_count=int(row[8] or 0),
        following_count=int(row[9] or 0),
        reactions_received=int(row[10] or 0),
    )


@router.patch("/users/me", response_model=UserProfile)
async def update_user_profile(
    body: UserProfileUpdate, session: DbSession, user: CurrentUser
) -> UserProfile:
    user.display_name = body.display_name
    await session.flush()
    return await user_profile(session, user)


@router.get("/users/me/stories", response_model=list[StoryRead])
async def my_stories(
    session: DbSession,
    user: CurrentUser,
    story_status: str | None = Query(
        default=None, alias="status", pattern="^(pending|approved|rejected)$"
    ),
) -> list[StoryRead]:
    statement = (
        select(Story, User.username)
        .outerjoin(User, Story.author_id == User.id)
        .where(Story.author_id == user.id)
        .order_by(Story.created_at.desc(), Story.id.desc())
    )
    if story_status:
        statement = statement.where(Story.status == story_status)
    rows = (await session.execute(statement)).all()
    return [_read_story(story, username) for story, username in rows]


@router.get("/users/me/bookmarks", response_model=list[StoryRead])
async def my_bookmarks(session: DbSession, user: CurrentUser) -> list[StoryRead]:
    rows = (
        await session.execute(
            select(Story, User.username)
            .join(Bookmark, Bookmark.story_id == Story.id)
            .outerjoin(User, User.id == Story.author_id)
            .where(Bookmark.user_id == user.id)
            .order_by(Bookmark.created_at.desc(), Bookmark.id.desc())
            .limit(100)
        )
    ).all()
    return [_read_story(story, username) for story, username in rows]


@router.get("/users/me/followers", response_model=list[UserSummary])
async def my_followers(session: DbSession, user: CurrentUser) -> list[UserSummary]:
    rows = (
        await session.execute(
            select(User.id, User.username, User.language)
            .join(Follow, Follow.follower_id == User.id)
            .where(Follow.followed_id == user.id)
            .order_by(Follow.id.desc())
            .limit(100)
        )
    ).all()
    return [
        UserSummary(id=user_id, username=username, language=language)
        for user_id, username, language in rows
    ]


@router.get("/users/me/following", response_model=list[UserSummary])
async def my_following(session: DbSession, user: CurrentUser) -> list[UserSummary]:
    rows = (
        await session.execute(
            select(User.id, User.username, User.language)
            .join(Follow, Follow.followed_id == User.id)
            .where(Follow.follower_id == user.id)
            .order_by(Follow.id.desc())
            .limit(100)
        )
    ).all()
    return [
        UserSummary(id=user_id, username=username, language=language)
        for user_id, username, language in rows
    ]


@router.get("/users/me/export")
async def export_user_data(session: DbSession, user: CurrentUser) -> dict[str, object]:
    stories = (
        await session.scalars(
            select(Story).where(Story.author_id == user.id).order_by(Story.id)
        )
    ).all()
    reactions = (
        await session.execute(
            select(Reaction.story_id, Reaction.kind, Reaction.created_at)
            .where(Reaction.user_id == user.id)
            .order_by(Reaction.id)
        )
    ).all()
    bookmarks = (
        await session.execute(
            select(Bookmark.story_id, Bookmark.created_at)
            .where(Bookmark.user_id == user.id)
            .order_by(Bookmark.id)
        )
    ).all()
    follows = (
        await session.execute(
            select(Follow.followed_id, Follow.created_at)
            .where(Follow.follower_id == user.id)
            .order_by(Follow.id)
        )
    ).all()
    followers = (
        await session.execute(
            select(Follow.follower_id, Follow.created_at)
            .where(Follow.followed_id == user.id)
            .order_by(Follow.id)
        )
    ).all()
    referrals = (
        await session.scalars(
            select(Referral).where(
                or_(
                    Referral.referrer_id == user.telegram_id,
                    Referral.referred_id == user.telegram_id,
                )
            )
        )
    ).all()
    notifications = (
        await session.execute(
            select(Notification.kind, Notification.payload, Notification.created_at)
            .where(Notification.telegram_id == user.telegram_id)
            .order_by(Notification.id)
        )
    ).all()
    votes = (
        await session.execute(
            select(Vote.story_id, Vote.value, Vote.created_at)
            .where(Vote.telegram_id == user.telegram_id)
            .order_by(Vote.id)
        )
    ).all()
    return {
        "user": {
            "telegram_id": user.telegram_id,
            "username": user.username,
            "language": user.language,
            "streak": user.streak,
            "blocked": user.blocked,
            "referral_points": user.referral_points,
            "contest_points": user.contest_points,
            "notifications_enabled": user.notifications_enabled,
            "created_at": user.created_at,
        },
        "stories": [
            {
                "id": story.id,
                "title": story.title,
                "body": story.body if story.body is not None else story.text,
                "category": story.category,
                "language": story.language,
                "anonymous": story.anonymous,
                "status": story.status,
                "reject_reason": story.reject_reason,
                "views": story.views,
                "created_at": story.created_at,
            }
            for story in stories
        ],
        "reactions": [
            {"story_id": story_id, "kind": kind, "created_at": created_at}
            for story_id, kind, created_at in reactions
        ],
        "bookmarks": [
            {"story_id": story_id, "created_at": created_at}
            for story_id, created_at in bookmarks
        ],
        "following": [
            {"user_id": target_id, "created_at": created_at}
            for target_id, created_at in follows
        ],
        "followers": [
            {"user_id": follower_id, "created_at": created_at}
            for follower_id, created_at in followers
        ],
        "referrals": [
            {
                "referrer_id": referral.referrer_id,
                "referred_id": referral.referred_id,
                "created_at": referral.created_at,
            }
            for referral in referrals
        ],
        "notifications": [
            {"kind": kind, "payload": payload, "created_at": created_at}
            for kind, payload, created_at in notifications
        ],
        "votes": [
            {"story_id": story_id, "value": value, "created_at": created_at}
            for story_id, value, created_at in votes
        ],
    }


@router.delete("/users/me", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user_data(session: DbSession, user: CurrentUser) -> Response:
    own_story_ids = select(Story.id).where(Story.author_id == user.id)
    await session.execute(
        delete(ModerationAction).where(ModerationAction.story_id.in_(own_story_ids))
    )
    await session.execute(
        delete(ModerationAction).where(ModerationAction.admin_id == user.telegram_id)
    )
    await session.execute(delete(Reaction).where(Reaction.user_id == user.id))
    await session.execute(delete(Bookmark).where(Bookmark.user_id == user.id))
    await session.execute(
        delete(Follow).where(
            or_(Follow.follower_id == user.id, Follow.followed_id == user.id)
        )
    )
    await session.execute(
        delete(Vote).where(
            or_(Vote.telegram_id == user.telegram_id, Vote.story_id.in_(own_story_ids))
        )
    )
    await session.execute(delete(Story).where(Story.author_id == user.id))
    await session.execute(
        delete(Notification).where(Notification.telegram_id == user.telegram_id)
    )
    await session.execute(
        delete(Referral).where(
            or_(
                Referral.referrer_id == user.telegram_id,
                Referral.referred_id == user.telegram_id,
            )
        )
    )
    await session.execute(
        update(Contest)
        .where(Contest.created_by == user.telegram_id)
        .values(created_by=0)
    )
    await session.execute(delete(User).where(User.id == user.id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/contests/active", response_model=ContestRead | None)
async def active_contest(session: DbSession) -> ContestRead | None:
    contest = await session.scalar(
        select(Contest)
        .where(Contest.status == "active", Contest.is_active.is_(True))
        .order_by(Contest.id.desc())
        .limit(1)
    )
    return ContestRead.model_validate(contest, from_attributes=True) if contest else None


@router.post(
    "/admin/contests",
    response_model=ContestRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_contest(
    body: ContestCreate, session: DbSession, admin: AdminUser
) -> ContestRead:
    active = await session.scalar(
        select(Contest.id).where(Contest.status.in_(("active", "scheduled")))
    )
    if active is not None:
        raise HTTPException(status_code=409, detail="A contest is already active or scheduled")
    now = datetime.now(UTC)
    contest = Contest(
        title=body.title,
        created_by=admin.telegram_id,
        starts_at=body.starts_at,
        ends_at=body.ends_at,
        prize_pool=body.prize_pool,
        status="scheduled" if body.starts_at > now else "active",
        is_active=body.starts_at <= now,
    )
    session.add(contest)
    await session.flush()
    return ContestRead.model_validate(contest, from_attributes=True)


@router.get(
    "/contests/{contest_id}/leaderboard",
    response_model=list[LeaderboardEntry],
)
async def contest_leaderboard(
    contest_id: int, session: DbSession, user: CurrentUser
) -> list[LeaderboardEntry]:
    contest_exists = await session.scalar(select(Contest.id).where(Contest.id == contest_id))
    if contest_exists is None:
        raise HTTPException(status_code=404, detail="Contest not found")
    rows = (
        await session.execute(
            select(
                Story,
                User.username,
                func.sum(
                    case(
                        (Reaction.id.is_(None), 0),
                        (Reaction.kind == "sad", -1),
                        else_=1,
                    )
                ).label("score"),
            )
            .outerjoin(Reaction, Reaction.story_id == Story.id)
            .outerjoin(User, User.id == Story.author_id)
            .where(Story.contest_id == contest_id, Story.status == "approved")
            .group_by(Story.id, User.username)
            .order_by(func.sum(
                case(
                    (Reaction.id.is_(None), 0),
                    (Reaction.kind == "sad", -1),
                    else_=1,
                )
            ).desc(), Story.id.asc())
            .limit(50)
        )
    ).all()
    return [
        LeaderboardEntry(
            story_id=story.id,
            title=story.title,
            author_username=None
            if story.anonymous
            else story.author_name or username,
            anonymous=story.anonymous,
            score=int(score),
        )
        for story, username, score in rows
    ]


@router.get("/admin/stories/pending", response_model=list[StoryRead])
async def pending_stories(session: DbSession, admin: AdminUser) -> list[StoryRead]:
    del admin
    rows = (
        await session.execute(
            select(Story, User.username)
            .outerjoin(User, User.id == Story.author_id)
            .where(Story.status == "pending")
            .order_by(Story.created_at.asc(), Story.id.asc())
            .limit(50)
        )
    ).all()
    return [_read_story(story, username) for story, username in rows]


@router.post(
    "/admin/stories/{story_id}/review-card",
    status_code=status.HTTP_202_ACCEPTED,
)
async def resend_review_card(
    story_id: int,
    request: Request,
    session: DbSession,
    admin: AdminUser,
) -> dict[str, int | str]:
    del admin
    story = await session.scalar(
        select(Story).where(Story.id == story_id, Story.status == "pending")
    )
    if story is None:
        raise HTTPException(status_code=404, detail="Pending story not found")
    settings = cast(Settings, request.app.state.settings)
    await _queue_story_review_cards(session, settings, story)
    await session.flush()
    return {"story_id": story_id, "status": "queued"}


@router.post("/admin/stories/{story_id}/moderation", response_model=StoryRead)
async def moderate_story(
    story_id: int,
    body: ModerateStory,
    session: DbSession,
    admin: AdminUser,
) -> StoryRead:
    story = await session.scalar(select(Story).where(Story.id == story_id))
    if story is None or story.status != "pending":
        raise HTTPException(status_code=404, detail="Pending story not found")
    action = ModerationAction(
        story_id=story.id,
        admin_id=admin.telegram_id,
        action=body.status,
        reason=body.reason if body.status == "rejected" else None,
    )
    session.add(action)
    await session.flush()
    if body.status == "approved":
        story.status = "processing"
        publication_key = f"publish-story-{story.id}"
        publication_payload = json.dumps(
            {"story_id": story.id, "admin_id": admin.telegram_id},
            separators=(",", ":"),
        )
        publication = await session.scalar(
            select(Notification).where(
                Notification.idempotency_key == publication_key
            )
        )
        if publication is None:
            session.add(
                Notification(
                    telegram_id=story.telegram_id,
                    kind="publish_story",
                    payload=publication_payload,
                    idempotency_key=publication_key,
                )
            )
        else:
            publication.telegram_id = story.telegram_id
            publication.kind = "publish_story"
            publication.payload = publication_payload
            publication.delivered = False
            publication.status = "pending"
            publication.attempts = 0
            publication.available_at = datetime.now(UTC)
            publication.locked_at = None
    else:
        story.status = "rejected"
        story.reject_reason = body.reason
        session.add(
            Notification(
                telegram_id=story.telegram_id,
                kind="story_moderated",
                payload=json.dumps(
                    {
                        "story_id": story.id,
                        "status": body.status,
                        "reason": body.reason,
                    },
                    ensure_ascii=False,
                ),
                idempotency_key=f"story-review-{action.id}",
            )
        )
    await session.flush()
    owner = await session.get(User, story.author_id) if story.author_id is not None else None
    return _read_story(story, owner.username if owner else None)
