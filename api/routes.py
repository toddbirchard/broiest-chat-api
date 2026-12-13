"""REST endpoints: thin wrappers over `chats.service`."""

from datetime import datetime
from typing import Annotated, AsyncIterator, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Security
from fastapi.responses import PlainTextResponse, RedirectResponse
from fastapi.security import APIKeyHeader
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from chats import service
from chats.schemas import Activity, ChatPage, RoomList, Trending
from config import settings
from database import async_session

# Enforcement happens in `APIKeyMiddleware`; this only documents the scheme so /docs has an Authorize button.
api_key_scheme = APIKeyHeader(name="X-API-Key", auto_error=False)
router = APIRouter()
chat_router = APIRouter(dependencies=[Security(api_key_scheme)])


async def get_session() -> AsyncIterator[AsyncSession]:
    async with async_session() as session:
        yield session


Session = Annotated[AsyncSession, Depends(get_session)]
Rooms = Annotated[
    Optional[list[str]],
    Query(description="Room name(s). Repeat the parameter or comma-separate. Omit for all rooms."),
]
ChatRooms = Annotated[
    Optional[list[str]],
    Query(
        description=(
            "Room name(s). Repeat the parameter or comma-separate. "
            f"Defaults to {', '.join(settings.DEFAULT_CHAT_ROOMS)}; pass `*` for every room."
        )
    ),
]
Order = Annotated[
    Literal["desc", "asc"],
    Query(description="`desc`: newest first (`next_cursor` pages back in time). `asc`: oldest first."),
]
Days = Annotated[Optional[float], Query(gt=0, description="Look back this many days from `end` (or now).")]
Start = Annotated[Optional[datetime], Query(description="Window start (ISO-8601, UTC if no offset). Overrides `days`.")]
End = Annotated[Optional[datetime], Query(description="Window end (ISO-8601, UTC if no offset). Defaults to now.")]
IncludeBots = Annotated[bool, Query(description="Include messages from bot accounts.")]
IncludeCommands = Annotated[bool, Query(description="Include `!command` messages.")]


def _bad_request(exc: service.QueryError) -> HTTPException:
    return HTTPException(status_code=422, detail=str(exc))


@router.get("/docs", include_in_schema=False)
async def docs_redirect() -> RedirectResponse:
    """Swagger UI lives at the root; keep the conventional /docs path working."""
    return RedirectResponse(url="/")


@router.get("/info", tags=["meta"], summary="Service index (no API key needed).")
async def index() -> dict:
    """What this service is and where everything lives, for people and LLMs alike."""
    return {
        "name": settings.APP_NAME,
        "description": settings.DESCRIPTION,
        "docs": "/",
        "openapi": "/openapi.json",
        "mcp": {"endpoint": "/mcp", "transport": "streamable-http"},
        "auth": (
            "none (development mode)"
            if settings.is_development
            else "Send `X-API-Key: <key>` or `Authorization: Bearer <key>`."
        ),
        "endpoints": {
            "GET /rooms": "Active rooms in a window, busiest first. Start here.",
            "GET /trending": "Top and rising words, phrases and link domains.",
            "GET /transcript": "Compact plain-text transcript, sampled to fit max_chars.",
            "GET /chats": "Paged messages as JSON, with search and username filters.",
            "GET /activity": "Messages per day, busiest hours, top chatters.",
            "GET /health": "Liveness and database check.",
            "GET /": "Swagger UI (interactive docs).",
        },
    }


@router.get("/health", tags=["meta"], summary="Liveness check (no API key needed).")
async def health(session: Session) -> dict:
    try:
        await session.execute(text("SELECT 1"))
        database = "ok"
    except Exception:  # noqa: BLE001 - report, don't raise, from a health probe
        database = "unavailable"
    return {"status": "ok" if database == "ok" else "degraded", "database": database}


@chat_router.get("/rooms", response_model=RoomList, tags=["chat"], summary="Rooms with activity in a window.")
async def list_rooms(
    session: Session, days: Days = 7, start: Start = None, end: End = None, include_bots: IncludeBots = False
) -> RoomList:
    """Start here: every room with messages in the window, busiest first."""
    try:
        return await service.list_rooms(session, days, start, end, include_bots)
    except service.QueryError as exc:
        raise _bad_request(exc) from exc


@chat_router.get("/chats", response_model=ChatPage, tags=["chat"], summary="Paged chat messages as JSON.")
async def get_chats(
    session: Session,
    room: ChatRooms = list(settings.DEFAULT_CHAT_ROOMS),
    days: Days = 3,
    start: Start = None,
    end: End = None,
    username: Annotated[Optional[str], Query(description="Only messages by this user.")] = None,
    search: Annotated[Optional[str], Query(description="Case-insensitive substring match on message text.")] = None,
    limit: Annotated[int, Query(ge=1, le=settings.MAX_PAGE_LIMIT, description="Messages per page.")] = 200,
    cursor: Annotated[Optional[int], Query(description="`next_cursor` from the previous page.")] = None,
    include_bots: IncludeBots = True,
    include_commands: IncludeCommands = False,
    order: Order = "desc",
) -> ChatPage:
    """Messages newest first, from the default rooms over the last 3 days, including bot messages but not
    `!commands`. Follow `next_cursor` to page further back."""
    try:
        return await service.get_chats(
            session, room, days, start, end, username, search, limit, cursor, include_bots, include_commands, order
        )
    except service.QueryError as exc:
        raise _bad_request(exc) from exc


@chat_router.get(
    "/transcript",
    response_class=PlainTextResponse,
    tags=["chat"],
    summary="Compact plain-text transcript, the most token-efficient way to read chat.",
)
async def get_transcript(
    session: Session,
    room: Rooms = None,
    days: Days = 3,
    start: Start = None,
    end: End = None,
    max_chars: Annotated[int, Query(ge=1_000, le=200_000)] = 60_000,
    include_bots: IncludeBots = False,
    include_commands: IncludeCommands = False,
) -> str:
    try:
        return await service.get_transcript(session, room, days, start, end, max_chars, include_bots, include_commands)
    except service.QueryError as exc:
        raise _bad_request(exc) from exc


@chat_router.get(
    "/activity", response_model=Activity, tags=["chat"], summary="Volume per day, busy hours, top chatters."
)
async def get_activity(
    session: Session,
    room: Rooms = None,
    days: Days = 7,
    start: Start = None,
    end: End = None,
    include_bots: IncludeBots = False,
) -> Activity:
    try:
        return await service.get_activity(session, room, days, start, end, include_bots)
    except service.QueryError as exc:
        raise _bad_request(exc) from exc


@chat_router.get("/trending", response_model=Trending, tags=["chat"], summary="Trending words, phrases and links.")
async def get_trending(
    session: Session,
    room: Rooms = None,
    days: Days = 3,
    start: Start = None,
    end: End = None,
    top_n: Annotated[int, Query(ge=1, le=200)] = 40,
) -> Trending:
    """Top terms in the window, and which are rising against the previous window of equal length."""
    try:
        return await service.get_trending_terms(session, room, days, start, end, top_n)
    except service.QueryError as exc:
        raise _bad_request(exc) from exc


router.include_router(chat_router)
