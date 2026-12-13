"""MCP tools: the same read-only queries as the REST API, for LLM clients that speak MCP."""

from datetime import datetime
from typing import Annotated, Literal, Optional

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from chats import service
from chats.schemas import Activity, ChatPage, RoomList, Trending
from config import settings
from database import async_session

INSTRUCTIONS = """\
Read-only access to chat logs from several Chatango rooms (usernames are real; IPs, emails and phone
numbers are redacted; !commands are excluded by default, and bot accounts are too, except in get_chats).
All times are UTC.

Suggested workflow for "what is chat talking about?":
1. list_rooms: see which rooms were active and how busy they were.
2. get_trending_terms: words, phrases and links that came up most, and which are newly rising.
3. get_transcript: read the actual conversation (compact text; sampled if it would exceed max_chars).
4. get_chats with `search`: dig into a specific topic, user or moment; page with `cursor`.
Use get_activity for volume by day/hour and the most active chatters."""

mcp = MCPServer(name="broiest-chat", title="Broiest Chat Logs", instructions=INSTRUCTIONS)

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)

Rooms = Annotated[
    Optional[list[str]], Field(description="Room names to include (from list_rooms). Omit for all rooms.")
]
ChatRooms = Annotated[
    Optional[list[str]],
    Field(
        description=(
            f"Room names to include (from list_rooms). Defaults to {', '.join(settings.DEFAULT_CHAT_ROOMS)}; "
            'pass ["*"] for every room.'
        )
    ),
]
Days = Annotated[Optional[float], Field(gt=0, description="Look back this many days from `end` (or now).")]
Start = Annotated[Optional[datetime], Field(description="Window start, ISO-8601 (UTC if no offset). Overrides `days`.")]
End = Annotated[Optional[datetime], Field(description="Window end, ISO-8601 (UTC if no offset). Defaults to now.")]
IncludeBots = Annotated[bool, Field(description="Include messages posted by bot accounts.")]
IncludeCommands = Annotated[bool, Field(description="Include `!command` messages sent to bots.")]


@mcp.tool(annotations=READ_ONLY)
async def list_rooms(
    days: Days = 7, start: Start = None, end: End = None, include_bots: IncludeBots = False
) -> RoomList:
    """List every room with messages in the window (default: last 7 days), busiest first, with counts."""
    try:
        async with async_session() as session:
            return await service.list_rooms(session, days, start, end, include_bots)
    except service.QueryError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool(annotations=READ_ONLY)
async def get_trending_terms(
    rooms: Rooms = None,
    days: Days = 3,
    start: Start = None,
    end: End = None,
    top_n: Annotated[int, Field(ge=1, le=200, description="How many terms to return per list.")] = 40,
) -> Trending:
    """The words, two-word phrases and link domains chat used most in the window (default: last 3 days).

    Each term carries `previous_count` and a `rising` score against the preceding window of equal length;
    `rising_terms` lists what is newly hot. The best starting point for picking topics or meme ideas.
    """
    try:
        async with async_session() as session:
            return await service.get_trending_terms(session, rooms, days, start, end, top_n)
    except service.QueryError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool(annotations=READ_ONLY)
async def get_transcript(
    rooms: Rooms = None,
    days: Days = 3,
    start: Start = None,
    end: End = None,
    max_chars: Annotated[int, Field(ge=1_000, le=200_000, description="Upper bound on output length.")] = 60_000,
    include_bots: IncludeBots = False,
    include_commands: IncludeCommands = False,
) -> str:
    """A compact plain-text transcript, grouped by room, one `[MM-DD HH:MM] user: message` line per message.

    When the window holds more than `max_chars` of chat, it returns evenly spaced excerpts of consecutive
    messages and says so at the top; narrow the window or rooms for the full text.
    """
    try:
        async with async_session() as session:
            return await service.get_transcript(
                session, rooms, days, start, end, max_chars, include_bots, include_commands
            )
    except service.QueryError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool(annotations=READ_ONLY)
async def get_chats(
    rooms: ChatRooms = list(settings.DEFAULT_CHAT_ROOMS),
    days: Days = 3,
    start: Start = None,
    end: End = None,
    username: Annotated[Optional[str], Field(description="Only messages by this user.")] = None,
    search: Annotated[Optional[str], Field(description="Case-insensitive substring to find in messages.")] = None,
    limit: Annotated[int, Field(ge=1, le=settings.MAX_PAGE_LIMIT, description="Messages per page.")] = 200,
    cursor: Annotated[Optional[int], Field(description="`next_cursor` from the previous page.")] = None,
    include_bots: IncludeBots = True,
    include_commands: IncludeCommands = False,
    order: Annotated[
        Literal["desc", "asc"], Field(description="`desc`: newest first (default). `asc`: oldest first.")
    ] = "desc",
) -> ChatPage:
    """Individual messages as structured data, newest first (default: last 3 days, bot replies included).

    Use `search` and `username` to drill into a topic. If `next_cursor` is not null, call again with it to
    page further back in time.
    """
    try:
        async with async_session() as session:
            return await service.get_chats(
                session,
                rooms,
                days,
                start,
                end,
                username,
                search,
                limit,
                cursor,
                include_bots,
                include_commands,
                order,
            )
    except service.QueryError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool(annotations=READ_ONLY)
async def get_activity(
    rooms: Rooms = None,
    days: Days = 7,
    start: Start = None,
    end: End = None,
    include_bots: IncludeBots = False,
) -> Activity:
    """Per-room message counts by day, the busiest hours (UTC) and the 10 most active chatters (default: 7 days)."""
    try:
        async with async_session() as session:
            return await service.get_activity(session, rooms, days, start, end, include_bots)
    except service.QueryError as exc:
        raise ToolError(str(exc)) from exc
