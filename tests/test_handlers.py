import html
from types import SimpleNamespace

from app.handlers import channel_pages
from app.moderation import is_moderation_blocked


def test_channel_pages_escape_and_respect_telegram_limits() -> None:
    story = SimpleNamespace(id=17, category="real")
    content = "<script>alert(1)</script>" * 1000

    text_pages = channel_pages(story, content, 4096)
    media_pages = channel_pages(story, content, 1024)

    assert len(text_pages) > 1
    assert len(media_pages) > len(text_pages)
    assert len(media_pages[0]) <= 1024
    assert all(len(page) <= 4096 for page in text_pages)
    assert all(len(page) <= 4096 for page in media_pages[1:])
    assert "".join(
        html.unescape(page.split("\n\n", maxsplit=1)[1]) for page in text_pages
    ) == content


def test_contact_filter_rejects_contacts_without_flagging_years_or_amounts() -> None:
    assert not is_moderation_blocked("I saved 1 500 000 so far in 2024.", set())
    assert is_moderation_blocked("Call me at +998 90 123 45 67", set())
    assert is_moderation_blocked("Email me at ali@example.com", set())
    assert is_moderation_blocked("Read https://example.com/story", set())
    assert is_moderation_blocked("Message me @ali_user", set())
    assert is_moderation_blocked("This contains a blocked term", {"blocked"})
