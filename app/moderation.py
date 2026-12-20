import re

EMAIL_PATTERN = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")
LINK_PATTERN = re.compile(
    r"(?i)(?:\bhttps?://\S+|\bwww\.\S+|\bt\.me/\S+|"
    r"(?<!@)\b(?:[a-z0-9-]+\.)+(?:com|net|org|ru|uz|io|info|me|biz|co|site|app|dev)\b)"
)
PHONE_CANDIDATE_PATTERN = re.compile(r"(?<!\w)\+?[\d\s()-]{8,}\d(?!\w)")
USERNAME_PATTERN = re.compile(r"(?<![\w@])@[A-Za-z0-9_]{5,32}\b")


def is_moderation_blocked(text: str | None, blocked_words: set[str]) -> bool:
    if not text:
        return False
    normalized = text.casefold()
    if (
        EMAIL_PATTERN.search(text)
        or LINK_PATTERN.search(text)
        or USERNAME_PATTERN.search(text)
        or any(
            len(re.sub(r"\D", "", match.group())) >= 9
            for match in PHONE_CANDIDATE_PATTERN.finditer(text)
        )
    ):
        return True
    return any(word.casefold() in normalized for word in blocked_words)
