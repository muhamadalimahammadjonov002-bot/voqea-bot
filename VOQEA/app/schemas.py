from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

StoryCategory = Literal["real", "history", "funny", "fiction"]
StoryLanguage = Literal["uz", "ru", "en"]
StoryStatus = Literal["pending", "processing", "approved", "rejected"]
ReactionKind = Literal["like", "laugh", "wow", "sad"]

StoryTitle = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
StoryBody = Annotated[str, StringConstraints(min_length=1, max_length=20_000)]
AuthorName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class StoryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: StoryTitle
    body: StoryBody
    author_name: AuthorName | None = None
    category: StoryCategory
    language: StoryLanguage
    anonymous: bool = False

    @model_validator(mode="after")
    def reject_blank_body(self) -> "StoryCreate":
        if not self.body.strip():
            raise ValueError("Story body cannot be blank")
        return self


class StoryUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: StoryTitle | None = None
    body: StoryBody | None = None
    author_name: AuthorName | None = None
    category: StoryCategory | None = None
    language: StoryLanguage | None = None
    anonymous: bool | None = None

    @model_validator(mode="after")
    def require_changes(self) -> "StoryUpdate":
        if not self.model_fields_set or (
            all(getattr(self, field) is None for field in self.model_fields_set)
            and "author_name" not in self.model_fields_set
        ):
            raise ValueError("At least one story field must be provided")
        if self.body is not None and not self.body.strip():
            raise ValueError("Story body cannot be blank")
        return self


class StoryRead(BaseModel):
    id: int
    title: str | None
    body: str | None
    category: str
    language: str
    anonymous: bool
    status: StoryStatus
    reject_reason: str | None
    views: int
    created_at: datetime
    author_username: str | None = None
    reactions: dict[str, int] = Field(default_factory=dict)


class StoryPage(BaseModel):
    items: list[StoryRead]
    next_cursor: str | None


class ReactionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: ReactionKind


class ModerateStory(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["approved", "rejected"]
    reason: Annotated[str | None, StringConstraints(max_length=500)] = None

    @model_validator(mode="after")
    def require_rejection_reason(self) -> "ModerateStory":
        if self.status == "rejected" and not (self.reason and self.reason.strip()):
            raise ValueError("A rejection reason is required")
        return self


class ContestCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    starts_at: datetime
    ends_at: datetime
    prize_pool: int = Field(default=0, ge=0, le=1_000_000_000)

    @model_validator(mode="after")
    def validate_period(self) -> "ContestCreate":
        if self.starts_at.tzinfo is None or self.ends_at.tzinfo is None:
            raise ValueError("Contest timestamps must include a timezone")
        if self.ends_at <= self.starts_at:
            raise ValueError("Contest end must be after its start")
        if self.ends_at <= datetime.now(UTC):
            raise ValueError("Contest end must be in the future")
        self.starts_at = self.starts_at.astimezone(UTC)
        self.ends_at = self.ends_at.astimezone(UTC)
        return self


class UserProfile(BaseModel):
    id: int
    username: str | None
    display_name: str | None
    language: str
    story_count: int
    approved_count: int
    pending_count: int
    rejected_count: int
    followers_count: int
    following_count: int
    reactions_received: int


class UserProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: AuthorName | None

    @model_validator(mode="after")
    def require_profile_field(self) -> "UserProfileUpdate":
        if "display_name" not in self.model_fields_set:
            raise ValueError("A profile field must be provided")
        return self


class UserSummary(BaseModel):
    id: int
    username: str | None
    language: str


class ContestRead(BaseModel):
    id: int
    title: str
    status: str
    starts_at: datetime | None
    ends_at: datetime | None


class LeaderboardEntry(BaseModel):
    story_id: int
    title: str | None
    author_username: str | None
    anonymous: bool
    score: int
