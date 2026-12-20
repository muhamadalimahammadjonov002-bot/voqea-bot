from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from httpx import AsyncClient
from sqlalchemy import func, select

from app.db import Database
from app.models import Notification, Reaction, Referral, Story, User
from app.outbox import NotificationWorker
from app.pagination import decode_cursor
from app.rate_limit import InMemoryRateLimiter


class PublicationBot:
    def __init__(self) -> None:
        self.message_id = 100

    async def send_message(self, *args, **kwargs) -> SimpleNamespace:
        self.message_id += 1
        return SimpleNamespace(message_id=self.message_id)

    async def edit_message_reply_markup(self, *args, **kwargs) -> None:
        return None


async def submit_story(
    client: AsyncClient,
    headers: dict[str, str],
    *,
    title: str = "A story",
    body: str = "Story body",
    author_name: str | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "title": title,
        "body": body,
        "category": "real",
        "language": "uz",
        "anonymous": False,
    }
    if author_name is not None:
        payload["author_name"] = author_name
    response = await client.post(
        "/api/v1/stories",
        headers=headers,
        json=payload,
    )
    assert response.status_code == 201, response.text
    return response.json()


async def approve_story(
    client: AsyncClient,
    authorization_headers,
    story_id: int,
    api_app,
) -> None:
    response = await client.post(
        f"/api/v1/admin/stories/{story_id}/moderation",
        headers=authorization_headers(123456),
        json={"status": "approved"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "processing"
    database = Database(api_app.state.database_url)
    database.settings = api_app.state.settings
    worker = NotificationWorker(
        PublicationBot(),
        database.sessions,
        minimum_interval=0,
        database=database,
    )
    await worker.deliver_batch(limit=100)
    story = await database.get_story(story_id)
    assert story is not None
    assert story.status == "approved"
    await database.close()


async def test_story_creation_is_pending_and_injection_is_data(
    api_client: AsyncClient, authorization_headers
) -> None:
    payload = "<script>alert(1)</script>'; DROP TABLE stories;--"
    created = await submit_story(
        api_client,
        authorization_headers(),
        title="Safe storage",
        body=payload,
    )
    assert created["status"] == "pending"
    assert created["body"] == payload

    story_id = int(created["id"])
    read = await api_client.get(
        f"/api/v1/stories/{story_id}", headers=authorization_headers()
    )
    assert read.status_code == 200
    assert read.json()["body"] == payload
    new_story = await submit_story(
        api_client,
        authorization_headers(),
        title="Database still exists",
    )
    assert new_story["status"] == "pending"


async def test_profile_name_edit_and_story_author_name(
    api_client: AsyncClient, authorization_headers
) -> None:
    headers = authorization_headers()
    updated = await api_client.patch(
        "/api/v1/users/me",
        headers=headers,
        json={"display_name": "My pen name"},
    )
    assert updated.status_code == 200
    assert updated.json()["display_name"] == "My pen name"

    profile_named_story = await submit_story(api_client, headers)
    assert profile_named_story["author_username"] == "My pen name"
    edited = await api_client.patch(
        f"/api/v1/stories/{profile_named_story['id']}",
        headers=headers,
        json={"author_name": "Edited pen name"},
    )
    assert edited.status_code == 200
    assert edited.json()["author_username"] == "Edited pen name"
    custom_story = await submit_story(api_client, headers, author_name="A different name")
    assert custom_story["author_username"] == "A different name"
    anonymous_story = await api_client.post(
        "/api/v1/stories",
        headers=headers,
        json={
            "title": "Anonymous",
            "body": "Story body",
            "author_name": "Must remain hidden",
            "category": "real",
            "language": "uz",
            "anonymous": True,
        },
    )
    assert anonymous_story.status_code == 201
    assert anonymous_story.json()["author_username"] is None

    invalid = await api_client.patch(
        "/api/v1/users/me",
        headers=headers,
        json={"display_name": "x" * 121},
    )
    assert invalid.status_code == 422


async def test_story_input_limits_and_forbid_extra_client_identity(
    api_client: AsyncClient, authorization_headers
) -> None:
    invalid_payloads = (
        {
            "title": "x" * 121,
            "body": "Body",
            "category": "real",
            "language": "uz",
        },
        {
            "title": "Title",
            "body": "x" * 20_001,
            "category": "real",
            "language": "uz",
        },
        {
            "title": "Title",
            "body": "Body",
            "category": "real",
            "language": "uz",
            "telegram_id": 999,
        },
        {
            "title": "Title",
            "body": "Body",
            "author_name": "x" * 121,
            "category": "real",
            "language": "uz",
        },
    )
    for payload in invalid_payloads:
        response = await api_client.post(
            "/api/v1/stories",
            headers=authorization_headers(),
            json=payload,
        )
        assert response.status_code == 422


async def test_moderation_filter_blocks_contacts_without_losing_normal_numbers(
    api_client: AsyncClient, api_app, authorization_headers
) -> None:
    api_app.state.settings = api_app.state.settings.model_copy(
        update={"blocked_words": {"prohibited"}}
    )
    blocked = await api_client.post(
        "/api/v1/stories",
        headers=authorization_headers(),
        json={
            "title": "My story",
            "body": "Please contact me at +998 90 123 45 67",
            "category": "real",
            "language": "uz",
        },
    )
    assert blocked.status_code == 422
    assert blocked.json()["detail"]["code"] == "blocked_content"

    allowed = await api_client.post(
        "/api/v1/stories",
        headers=authorization_headers(),
        json={
            "title": "My story",
            "body": "I saved 1 500 000 during 2024.",
            "category": "real",
            "language": "uz",
        },
    )
    assert allowed.status_code == 201
async def test_authorization_prevents_editing_another_users_story(
    api_client: AsyncClient, authorization_headers
) -> None:
    story = await submit_story(api_client, authorization_headers())
    response = await api_client.patch(
        f"/api/v1/stories/{story['id']}",
        headers=authorization_headers(99),
        json={"title": "Hijacked"},
    )
    assert response.status_code == 404

    author_stories = await api_client.get(
        "/api/v1/users/me/stories", headers=authorization_headers()
    )
    assert author_stories.status_code == 200
    assert author_stories.json()[0]["title"] == "A story"
    invalid_status = await api_client.get(
        "/api/v1/users/me/stories?status=unknown",
        headers=authorization_headers(),
    )
    assert invalid_status.status_code == 422
    null_update = await api_client.patch(
        f"/api/v1/stories/{story['id']}",
        headers=authorization_headers(),
        json={"title": None},
    )
    assert null_update.status_code == 422


async def test_only_admins_moderate_and_rejection_preserves_story_text(
    api_client: AsyncClient, authorization_headers
) -> None:
    payload = "Please retain this text. <img src=x onerror=alert(1)>"
    story = await submit_story(
        api_client, authorization_headers(), body=payload
    )
    story_id = int(story["id"])
    denied = await api_client.post(
        f"/api/v1/admin/stories/{story_id}/moderation",
        headers=authorization_headers(99),
        json={"status": "rejected", "reason": "Not accepted"},
    )
    assert denied.status_code == 403

    missing_reason = await api_client.post(
        f"/api/v1/admin/stories/{story_id}/moderation",
        headers=authorization_headers(123456),
        json={"status": "rejected"},
    )
    assert missing_reason.status_code == 422

    rejected = await api_client.post(
        f"/api/v1/admin/stories/{story_id}/moderation",
        headers=authorization_headers(123456),
        json={"status": "rejected", "reason": "Please revise"},
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["body"] == payload
    assert rejected.json()["reject_reason"] == "Please revise"
    assert rejected.json()["author_username"] == "ali"


async def test_rejected_story_edit_requeues_admin_review(
    api_client: AsyncClient, authorization_headers
) -> None:
    story = await submit_story(api_client, authorization_headers())
    story_id = int(story["id"])
    rejected = await api_client.post(
        f"/api/v1/admin/stories/{story_id}/moderation",
        headers=authorization_headers(123456),
        json={"status": "rejected", "reason": "Please revise"},
    )
    assert rejected.status_code == 200

    edited = await api_client.patch(
        f"/api/v1/stories/{story_id}",
        headers=authorization_headers(),
        json={"body": "Revised story text"},
    )
    assert edited.status_code == 200
    assert edited.json()["status"] == "pending"
    assert edited.json()["body"] == "Revised story text"
    assert edited.json()["reject_reason"] is None

    denied = await api_client.post(
        f"/api/v1/admin/stories/{story_id}/review-card",
        headers=authorization_headers(99),
    )
    resent = await api_client.post(
        f"/api/v1/admin/stories/{story_id}/review-card",
        headers=authorization_headers(123456),
    )
    pending = await api_client.get(
        "/api/v1/admin/stories/pending",
        headers=authorization_headers(123456),
    )
    assert denied.status_code == 403
    assert resent.status_code == 202
    assert pending.json()[0]["id"] == story_id


async def test_reaction_is_channel_only_single_and_not_self(
    api_client: AsyncClient,
    api_app,
    authorization_headers,
) -> None:
    story = await submit_story(api_client, authorization_headers())
    story_id = int(story["id"])
    await approve_story(api_client, authorization_headers, story_id, api_app)
    vote_url = f"/api/v1/stories/{story_id}/reactions"

    self_reaction = await api_client.post(
        vote_url,
        headers=authorization_headers(),
        json={"kind": "like"},
    )
    assert self_reaction.status_code == 403

    voter_headers = authorization_headers(789)
    first = await api_client.post(
        vote_url, headers=voter_headers, json={"kind": "laugh"}
    )
    second = await api_client.post(
        vote_url, headers=voter_headers, json={"kind": "wow"}
    )
    assert first.status_code == 201
    assert second.status_code == 409

    async def not_a_member(telegram_id: int) -> bool:
        return False

    api_app.state.channel_membership_verifier = not_a_member
    not_member = await api_client.post(
        vote_url,
        headers=authorization_headers(987),
        json={"kind": "like"},
    )
    assert not_member.status_code == 403


async def test_story_action_qualifies_pending_referral_only_after_membership(
    api_client: AsyncClient,
    api_app,
    authorization_headers,
) -> None:
    async with api_app.state.session_factory() as session:
        async with session.begin():
            session.add(User(telegram_id=901, username="referrer"))
            session.add(Referral(referrer_id=901, referred_id=789))

    await submit_story(api_client, authorization_headers(789))

    async with api_app.state.session_factory() as session:
        referrer = await session.scalar(
            select(User).where(User.telegram_id == 901)
        )
        referral = await session.scalar(
            select(Referral).where(Referral.referred_id == 789)
        )
        notification_count = await session.scalar(
            select(func.count(Notification.id)).where(
                Notification.idempotency_key == "referral-qualified-789"
            )
        )
        assert referrer is not None and referrer.referral_points == 5
        assert referral is not None and referral.qualified is True
        assert notification_count == 1


async def test_suspicious_reaction_velocity_is_flagged_and_notifies_admins(
    api_client: AsyncClient,
    api_app,
    authorization_headers,
) -> None:
    async with api_app.state.session_factory() as session:
        async with session.begin():
            author = User(telegram_id=600, username="author")
            voter = User(telegram_id=789, username="reader")
            session.add_all((author, voter))
            await session.flush()
            stories = [
                Story(
                    telegram_id=author.telegram_id,
                    author_id=author.id,
                    title=f"Story {index}",
                    body="Story body",
                    text="Story body",
                    category="real",
                    language="en",
                    content_type="text",
                    status="approved",
                )
                for index in range(5)
            ]
            session.add_all(stories)
            await session.flush()
            for story in stories[:4]:
                session.add(
                    Reaction(
                        story_id=story.id,
                        user_id=voter.id,
                        kind="like",
                        created_at=datetime.now(UTC) - timedelta(minutes=1),
                    )
                )
            target_story_id = stories[4].id

    response = await api_client.post(
        f"/api/v1/stories/{target_story_id}/reactions",
        headers=authorization_headers(789),
        json={"kind": "wow"},
    )
    assert response.status_code == 201

    async with api_app.state.session_factory() as session:
        reaction = await session.scalar(
            select(Reaction).where(
                Reaction.story_id == target_story_id,
                Reaction.user_id
                == select(User.id)
                .where(User.telegram_id == 789)
                .scalar_subquery(),
            )
        )
        alert = await session.scalar(
            select(Notification).where(Notification.kind == "suspicious_vote")
        )
        assert reaction is not None and reaction.suspicious is True
        assert alert is not None
        assert "789" in alert.payload


async def test_feed_uses_signed_following_and_cursor_pagination(
    api_client: AsyncClient, authorization_headers, api_app
) -> None:
    first = await submit_story(
        api_client, authorization_headers(), title="City and rain"
    )
    second = await submit_story(
        api_client, authorization_headers(), title="Another city"
    )
    await approve_story(api_client, authorization_headers, int(first["id"]), api_app)
    await approve_story(api_client, authorization_headers, int(second["id"]), api_app)

    initial = await api_client.get(
        "/api/v1/stories?limit=1", headers=authorization_headers(123456)
    )
    assert initial.status_code == 200
    assert initial.json()["next_cursor"]
    next_page = await api_client.get(
        "/api/v1/stories",
        params={"limit": 1, "cursor": initial.json()["next_cursor"]},
        headers=authorization_headers(123456),
    )
    assert next_page.status_code == 200
    assert initial.json()["items"][0]["id"] != next_page.json()["items"][0]["id"]

    filtered = await api_client.get(
        "/api/v1/stories",
        params={"category": "real", "language": "uz", "search": "city"},
        headers=authorization_headers(123456),
    )
    invalid_cursor = await api_client.get(
        "/api/v1/stories",
        params={"cursor": "not-base64!"},
        headers=authorization_headers(123456),
    )
    assert len(filtered.json()["items"]) == 2
    assert invalid_cursor.status_code == 422

    owner_profile = await api_client.get(
        "/api/v1/users/me", headers=authorization_headers()
    )
    owner_id = owner_profile.json()["id"]
    follow = await api_client.post(
        f"/api/v1/users/{owner_id}/follow", headers=authorization_headers(456)
    )
    assert follow.status_code == 204
    following = await api_client.get(
        "/api/v1/stories?sort=following", headers=authorization_headers(456)
    )
    assert {item["id"] for item in following.json()["items"]} == {
        first["id"],
        second["id"],
    }

    injection_search = await api_client.get(
        "/api/v1/stories",
        params={"search": "' OR 1=1 --"},
        headers=authorization_headers(456),
    )
    assert injection_search.status_code == 200
    assert injection_search.json()["items"] == []


async def test_popular_cursor_uses_a_stable_time_anchor(
    api_client: AsyncClient, authorization_headers, api_app
) -> None:
    first = await submit_story(
        api_client, authorization_headers(), title="First popular story"
    )
    second = await submit_story(
        api_client, authorization_headers(), title="Second popular story"
    )
    third = await submit_story(
        api_client, authorization_headers(), title="Third popular story"
    )
    await approve_story(api_client, authorization_headers, int(first["id"]), api_app)
    await approve_story(api_client, authorization_headers, int(second["id"]), api_app)
    await approve_story(api_client, authorization_headers, int(third["id"]), api_app)

    initial = await api_client.get(
        "/api/v1/stories?sort=popular&limit=1",
        headers=authorization_headers(123456),
    )
    assert initial.status_code == 200
    initial_cursor = decode_cursor(initial.json()["next_cursor"], "popular")
    next_page = await api_client.get(
        "/api/v1/stories",
        params={
            "sort": "popular",
            "limit": 1,
            "cursor": initial.json()["next_cursor"],
        },
        headers=authorization_headers(123456),
    )
    assert next_page.status_code == 200
    next_cursor = decode_cursor(next_page.json()["next_cursor"], "popular")
    assert initial_cursor.as_of == next_cursor.as_of
    assert initial.json()["items"][0]["id"] != next_page.json()["items"][0]["id"]


async def test_social_contest_and_membership_routes(
    api_client: AsyncClient,
    api_app,
    authorization_headers,
) -> None:
    now = datetime.now(UTC)
    contest_response = await api_client.post(
        "/api/v1/admin/contests",
        headers=authorization_headers(123456),
        json={
            "title": "Weekly stories",
            "starts_at": (now - timedelta(hours=1)).isoformat(),
            "ends_at": (now + timedelta(days=7)).isoformat(),
            "prize_pool": 100,
        },
    )
    assert contest_response.status_code == 201, contest_response.text
    contest_id = contest_response.json()["id"]
    duplicate_contest = await api_client.post(
        "/api/v1/admin/contests",
        headers=authorization_headers(123456),
        json={
            "title": "Another contest",
            "starts_at": (now - timedelta(hours=1)).isoformat(),
            "ends_at": (now + timedelta(days=7)).isoformat(),
        },
    )
    assert duplicate_contest.status_code == 409
    active = await api_client.get(
        "/api/v1/contests/active", headers=authorization_headers()
    )
    assert active.json()["id"] == contest_id

    story = await submit_story(api_client, authorization_headers())
    story_id = int(story["id"])
    await approve_story(api_client, authorization_headers, story_id, api_app)
    leaderboard = await api_client.get(
        f"/api/v1/contests/{contest_id}/leaderboard",
        headers=authorization_headers(),
    )
    assert leaderboard.status_code == 200
    assert leaderboard.json()[0]["story_id"] == story_id
    bookmark_url = f"/api/v1/stories/{story_id}/bookmark"
    assert (
        await api_client.put(bookmark_url, headers=authorization_headers(456))
    ).status_code == 204
    assert (
        await api_client.put(bookmark_url, headers=authorization_headers(456))
    ).status_code == 204
    bookmarks = await api_client.get(
        "/api/v1/users/me/bookmarks", headers=authorization_headers(456)
    )
    assert [item["id"] for item in bookmarks.json()] == [story_id]

    owner_profile = await api_client.get(
        "/api/v1/users/me", headers=authorization_headers()
    )
    owner_id = owner_profile.json()["id"]
    follow_url = f"/api/v1/users/{owner_id}/follow"
    assert (
        await api_client.post(follow_url, headers=authorization_headers(456))
    ).status_code == 204
    assert (
        await api_client.post(follow_url, headers=authorization_headers(456))
    ).status_code == 204
    voter_profile = await api_client.get(
        "/api/v1/users/me", headers=authorization_headers(456)
    )
    voter_id = voter_profile.json()["id"]
    followers = await api_client.get(
        "/api/v1/users/me/followers", headers=authorization_headers()
    )
    assert followers.json()[0]["id"] == voter_id
    following = await api_client.get(
        "/api/v1/users/me/following", headers=authorization_headers(456)
    )
    assert following.json()[0]["id"] == owner_id

    api_app.state.channel_membership_verifier = None
    unavailable_vote = await api_client.post(
        f"/api/v1/stories/{story_id}/reactions",
        headers=authorization_headers(789),
        json={"kind": "like"},
    )
    assert unavailable_vote.status_code == 503

    exported = await api_client.get(
        "/api/v1/users/me/export", headers=authorization_headers(456)
    )
    assert exported.json()["bookmarks"][0]["story_id"] == story_id
    assert exported.json()["following"][0]["user_id"] == owner_id
    removed = await api_client.delete(
        "/api/v1/users/me", headers=authorization_headers(456)
    )
    assert removed.status_code == 204
    assert (
        await api_client.get("/api/v1/users/me/followers", headers=authorization_headers())
    ).json() == []
    assert (
        await api_client.get("/api/v1/users/me/bookmarks", headers=authorization_headers(456))
    ).json() == []


async def test_story_views_reactions_bookmarks_and_follow_guards(
    api_client: AsyncClient,
    api_app,
    authorization_headers,
) -> None:
    story = await submit_story(api_client, authorization_headers())
    story_id = int(story["id"])
    await approve_story(api_client, authorization_headers, story_id, api_app)

    owner_view = await api_client.get(
        f"/api/v1/stories/{story_id}", headers=authorization_headers()
    )
    external_view = await api_client.get(
        f"/api/v1/stories/{story_id}", headers=authorization_headers(501)
    )
    assert owner_view.json()["views"] == 0
    assert external_view.json()["views"] == 1

    reacted = await api_client.post(
        f"/api/v1/stories/{story_id}/reactions",
        headers=authorization_headers(501),
        json={"kind": "wow"},
    )
    detail = await api_client.get(
        f"/api/v1/stories/{story_id}", headers=authorization_headers()
    )
    assert reacted.status_code == 201
    assert detail.json()["reactions"]["wow"] == 1

    invalid_reaction = await api_client.post(
        "/api/v1/stories/99999/reactions",
        headers=authorization_headers(502),
        json={"kind": "like"},
    )
    assert invalid_reaction.status_code == 404

    bookmark_url = f"/api/v1/stories/{story_id}/bookmark"
    await api_client.put(bookmark_url, headers=authorization_headers(501))
    removed = await api_client.delete(
        bookmark_url, headers=authorization_headers(501)
    )
    assert removed.status_code == 204
    assert (
        await api_client.get(
            "/api/v1/users/me/bookmarks", headers=authorization_headers(501)
        )
    ).json() == []

    profile = await api_client.get(
        "/api/v1/users/me", headers=authorization_headers()
    )
    owner_id = profile.json()["id"]
    self_follow = await api_client.post(
        f"/api/v1/users/{owner_id}/follow", headers=authorization_headers()
    )
    missing_follow = await api_client.post(
        "/api/v1/users/99999/follow", headers=authorization_headers(501)
    )
    assert self_follow.status_code == 409
    assert missing_follow.status_code == 404

    target_profile = await api_client.get(
        "/api/v1/users/me", headers=authorization_headers(501)
    )
    target_id = target_profile.json()["id"]
    follow_url = f"/api/v1/users/{target_id}/follow"
    await api_client.post(follow_url, headers=authorization_headers())
    unfollowed = await api_client.delete(
        follow_url, headers=authorization_headers()
    )
    assert unfollowed.status_code == 204
    assert (
        await api_client.get(
            "/api/v1/users/me/following", headers=authorization_headers()
        )
    ).json() == []


async def test_empty_contests_and_unknown_leaderboard(
    api_client: AsyncClient, authorization_headers
) -> None:
    active = await api_client.get(
        "/api/v1/contests/active", headers=authorization_headers()
    )
    missing = await api_client.get(
        "/api/v1/contests/99999/leaderboard",
        headers=authorization_headers(),
    )
    assert active.status_code == 200
    assert active.json() is None
    assert missing.status_code == 404


async def test_profile_export_and_account_deletion(
    api_client: AsyncClient, authorization_headers
) -> None:
    story = await submit_story(api_client, authorization_headers())
    profile = await api_client.get("/api/v1/users/me", headers=authorization_headers())
    assert profile.status_code == 200
    assert profile.json()["story_count"] == 1

    exported = await api_client.get(
        "/api/v1/users/me/export", headers=authorization_headers()
    )
    assert exported.status_code == 200
    assert exported.json()["stories"][0]["id"] == story["id"]

    deleted = await api_client.delete(
        "/api/v1/users/me", headers=authorization_headers()
    )
    assert deleted.status_code == 204
    empty_profile = await api_client.get(
        "/api/v1/users/me", headers=authorization_headers()
    )
    assert empty_profile.status_code == 200
    assert empty_profile.json()["story_count"] == 0


async def test_rate_limit_blocks_excess_authenticated_writes(
    api_client: AsyncClient, api_app, authorization_headers
) -> None:
    api_app.state.settings = api_app.state.settings.model_copy(
        update={"api_requests_per_minute": 1}
    )
    api_app.state.rate_limiter = InMemoryRateLimiter()
    first = await api_client.post(
        "/api/v1/stories",
        headers=authorization_headers(),
        json={
            "title": "First",
            "body": "Story",
            "category": "real",
            "language": "uz",
        },
    )
    second = await api_client.post(
        "/api/v1/stories",
        headers=authorization_headers(),
        json={
            "title": "Second",
            "body": "Story",
            "category": "real",
            "language": "uz",
        },
    )
    assert first.status_code == 201
    assert second.status_code == 429
