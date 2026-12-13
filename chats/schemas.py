"""Response models. These define every field the API can return; nothing else leaves the service."""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ChatMessage(_Strict):
    id: int
    room: str
    username: str
    message: str = Field(description="Message text with IPs, emails and phone numbers redacted.")
    created_at: Optional[datetime] = Field(description="UTC timestamp.")


class ChatPage(_Strict):
    room: Optional[str] = Field(description="Rooms searched, comma-separated. Null means every room.")
    start: datetime
    end: datetime
    order: Literal["desc", "asc"] = Field(description="`desc`: newest first. `asc`: oldest first.")
    count: int
    messages: list[ChatMessage]
    next_cursor: Optional[int] = Field(
        description=(
            "Pass as `cursor` to fetch the next page: older messages when `order` is `desc`, newer when `asc`. "
            "Null when there are no more messages."
        )
    )


class RoomSummary(_Strict):
    room: str
    message_count: int
    unique_users: int
    first_message_at: Optional[datetime]
    last_message_at: Optional[datetime]


class RoomList(_Strict):
    start: datetime
    end: datetime
    rooms: list[RoomSummary]


class DailyCount(_Strict):
    date: str
    messages: int


class UserCount(_Strict):
    username: str
    messages: int


class HourCount(_Strict):
    hour_utc: int
    messages: int


class RoomActivity(_Strict):
    room: str
    total_messages: int
    per_day: list[DailyCount]
    busiest_hours_utc: list[HourCount]
    top_chatters: list[UserCount]


class Activity(_Strict):
    start: datetime
    end: datetime
    rooms: list[RoomActivity]


class TermCount(_Strict):
    term: str
    count: int
    previous_count: int = Field(description="Occurrences in the preceding window of equal length.")
    rising: float = Field(description="Growth versus the previous window; higher means newly hot.")
    rooms: list[str] = Field(description="Rooms where the term appeared in this window.")


class DomainCount(_Strict):
    domain: str
    count: int


class Trending(_Strict):
    start: datetime
    end: datetime
    rooms: Optional[list[str]]
    messages_scanned: int
    truncated: bool = Field(description="True when the scan cap was hit and only the newest messages were counted.")
    top_terms: list[TermCount]
    top_phrases: list[TermCount]
    rising_terms: list[TermCount]
    top_link_domains: list[DomainCount]
