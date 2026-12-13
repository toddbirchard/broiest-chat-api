"""Read-only queries against the `chat` table, shared by the REST and MCP interfaces.

Every message that leaves this module has passed through `scrub.redact`, and only the columns
`id, room, username, message, created_at` are ever selected.
"""

import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional, Sequence

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from chats.schemas import (
    Activity,
    ChatMessage,
    ChatPage,
    DailyCount,
    DomainCount,
    HourCount,
    RoomActivity,
    RoomList,
    RoomSummary,
    TermCount,
    Trending,
    UserCount,
)
from chats.scrub import redact
from chats.topics import TermStats, rising_score
from config import settings
from database.models import Chat

UTC = timezone.utc
TRANSCRIPT_LINE_MAX = 400
TRANSCRIPT_BLOCK = 25  # Sampled transcripts keep runs of this many lines so conversations stay readable.
MIN_TERM_COUNT = 3


class QueryError(ValueError):
    """Invalid query parameters (reported to clients as a 422 / tool error)."""


# --------------------------------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------------------------------


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """Interpret naive datetimes as UTC (the database stores UTC) and return aware UTC datetimes."""
    if dt is None:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _to_db(dt: datetime) -> datetime:
    """Naive UTC, as stored by MySQL `CURRENT_TIMESTAMP` on a UTC server."""
    return dt.astimezone(UTC).replace(tzinfo=None)


def resolve_window(
    days: Optional[float] = None, start: Optional[datetime] = None, end: Optional[datetime] = None, default_days=3
) -> tuple[datetime, datetime]:
    """Turn `days` and/or explicit `start`/`end` into an aware UTC window, enforcing the maximum span."""
    end = _as_utc(end) or datetime.now(UTC)
    if start is None:
        span = days if days is not None else default_days
        if span <= 0:
            raise QueryError("`days` must be greater than 0.")
        start = end - timedelta(days=span)
    start = _as_utc(start)
    if start >= end:
        raise QueryError("`start` must be before `end`.")
    if end - start > timedelta(days=settings.MAX_WINDOW_DAYS):
        raise QueryError(f"The time window may span at most {settings.MAX_WINDOW_DAYS} days.")
    return start, end


def normalize_rooms(rooms: Optional[Sequence[str]]) -> Optional[list[str]]:
    """Accept `room`, `#room`, or comma-separated values; return None for "all rooms"."""
    if not rooms:
        return None
    cleaned = []
    for value in rooms:
        for part in str(value).split(","):
            part = part.strip().lstrip("#").strip()
            if part and part not in cleaned:
                cleaned.append(part)
    return cleaned or None


def _conditions(
    start: datetime,
    end: datetime,
    rooms: Optional[list[str]] = None,
    include_bots: bool = False,
    include_commands: bool = False,
    username: Optional[str] = None,
    search: Optional[str] = None,
) -> list[ColumnElement[bool]]:
    conds: list[ColumnElement[bool]] = [Chat.created_at >= _to_db(start), Chat.created_at < _to_db(end)]
    if rooms:
        conds.append(Chat.room.in_(rooms))
    if not include_bots and settings.BOT_USERNAMES:
        conds.append(func.lower(Chat.username).not_in([bot.lower() for bot in settings.BOT_USERNAMES]))
    if not include_commands:
        conds.append(Chat.message.not_like("!%"))
    if username:
        conds.append(func.lower(Chat.username) == username.strip().lower())
    if search:
        escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        conds.append(Chat.message.like(f"%{escaped}%", escape="\\"))
    return conds


def _message(row) -> ChatMessage:
    return ChatMessage(
        id=row.id,
        room=row.room,
        username=row.username,
        message=redact(row.message),
        created_at=_as_utc(row.created_at),
    )


async def _newest_rows(session: AsyncSession, columns, conds, cap: int) -> tuple[list, bool]:
    """Fetch up to `cap` of the newest matching rows, returned oldest-first, plus whether the cap was hit."""
    query = select(*columns).where(*conds).order_by(Chat.id.desc()).limit(cap + 1)
    rows = (await session.execute(query)).all()
    truncated = len(rows) > cap
    rows = rows[:cap]
    rows.reverse()
    return rows, truncated


# --------------------------------------------------------------------------------------------------
# Queries
# --------------------------------------------------------------------------------------------------


async def list_rooms(
    session: AsyncSession,
    days: Optional[float] = 7,
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
    include_bots: bool = False,
) -> RoomList:
    """Rooms with activity in the window, busiest first."""
    start, end = resolve_window(days, start, end, default_days=7)
    query = (
        select(
            Chat.room,
            func.count(Chat.id).label("message_count"),
            func.count(func.distinct(Chat.username)).label("unique_users"),
            func.min(Chat.created_at).label("first_message_at"),
            func.max(Chat.created_at).label("last_message_at"),
        )
        .where(*_conditions(start, end, include_bots=include_bots, include_commands=True))
        .group_by(Chat.room)
        .order_by(func.count(Chat.id).desc())
    )
    rows = (await session.execute(query)).all()
    return RoomList(
        start=start,
        end=end,
        rooms=[
            RoomSummary(
                room=row.room,
                message_count=row.message_count,
                unique_users=row.unique_users,
                first_message_at=_as_utc(row.first_message_at),
                last_message_at=_as_utc(row.last_message_at),
            )
            for row in rows
        ],
    )


ALL_ROOMS = "*"
ChatOrder = Literal["desc", "asc"]


def resolve_chat_rooms(rooms: Optional[Sequence[str]]) -> Optional[list[str]]:
    """Rooms for `get_chats`: the configured defaults when none are given, or None (all rooms) for `*`."""
    room_list = normalize_rooms(rooms if rooms else settings.DEFAULT_CHAT_ROOMS)
    if room_list and ALL_ROOMS in room_list:
        return None
    return room_list


async def get_chats(
    session: AsyncSession,
    rooms: Optional[Sequence[str]] = None,
    days: Optional[float] = 3,
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
    username: Optional[str] = None,
    search: Optional[str] = None,
    limit: int = 200,
    cursor: Optional[int] = None,
    include_bots: bool = True,
    include_commands: bool = False,
    order: ChatOrder = "desc",
) -> ChatPage:
    """A page of messages, newest first by default. Continue with `cursor=next_cursor`.

    Rooms default to `settings.DEFAULT_CHAT_ROOMS`; pass `*` for every room.
    """
    if limit < 1 or limit > settings.MAX_PAGE_LIMIT:
        raise QueryError(f"`limit` must be between 1 and {settings.MAX_PAGE_LIMIT}.")
    if order not in ("desc", "asc"):
        raise QueryError("`order` must be `desc` (newest first) or `asc` (oldest first).")
    start, end = resolve_window(days, start, end, default_days=3)
    room_list = resolve_chat_rooms(rooms)
    conds = _conditions(start, end, room_list, include_bots, include_commands, username, search)
    newest_first = order == "desc"
    if cursor is not None:
        conds.append(Chat.id < cursor if newest_first else Chat.id > cursor)
    query = (
        select(Chat.id, Chat.room, Chat.username, Chat.message, Chat.created_at)
        .where(*conds)
        .order_by(Chat.id.desc() if newest_first else Chat.id.asc())
        .limit(limit + 1)
    )
    rows = (await session.execute(query)).all()
    has_more = len(rows) > limit
    messages = [_message(row) for row in rows[:limit]]
    return ChatPage(
        room=",".join(room_list) if room_list else None,
        start=start,
        end=end,
        order=order,
        count=len(messages),
        messages=messages,
        next_cursor=messages[-1].id if has_more and messages else None,
    )


def _transcript_line(created_at: Optional[datetime], username: str, message: str) -> str:
    text = re.sub(r"\s+", " ", redact(message)).strip()
    if len(text) > TRANSCRIPT_LINE_MAX:
        text = text[: TRANSCRIPT_LINE_MAX - 1] + "…"
    stamp = created_at.strftime("%m-%d %H:%M") if created_at else "??-?? ??:??"
    return f"[{stamp}] {username}: {text}"


def _sample_blocks(lines: list[str], budget: int) -> tuple[list[str], int]:
    """Keep evenly spaced runs of consecutive lines that fit in `budget` characters.

    Returns the output lines (with skip markers) and how many original lines were kept.
    """
    total = sum(len(line) + 1 for line in lines)
    if total <= budget:
        return lines, len(lines)
    # Shrink the run length on small budgets so excerpts still span the whole window (aim for 4+ runs).
    lines_that_fit = budget / (total / len(lines))
    block_size = max(3, min(TRANSCRIPT_BLOCK, int(lines_that_fit // 4)))
    blocks = [lines[i : i + block_size] for i in range(0, len(lines), block_size)]
    avg_block = total / len(blocks) + 40  # + skip marker
    keep = max(1, min(len(blocks), int(budget // avg_block)))
    if keep == 1:
        chosen = [len(blocks) // 2]
    else:
        chosen = sorted({round(i * (len(blocks) - 1) / (keep - 1)) for i in range(keep)})
    out: list[str] = []
    kept = 0
    previous = -1
    for index in chosen:
        skipped = sum(len(block) for block in blocks[previous + 1 : index])
        if skipped:
            out.append(f"  … {skipped} messages skipped …")
        out.extend(blocks[index])
        kept += len(blocks[index])
        previous = index
    trailing = sum(len(block) for block in blocks[previous + 1 :])
    if trailing:
        out.append(f"  … {trailing} messages skipped …")
    return out, kept


async def get_transcript(
    session: AsyncSession,
    rooms: Optional[Sequence[str]] = None,
    days: Optional[float] = 3,
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
    max_chars: int = 60_000,
    include_bots: bool = False,
    include_commands: bool = False,
) -> str:
    """Compact plain-text transcript grouped by room; sampled into even excerpts when over `max_chars`."""
    if max_chars < 1_000 or max_chars > settings.MAX_TRANSCRIPT_CHARS:
        raise QueryError(f"`max_chars` must be between 1000 and {settings.MAX_TRANSCRIPT_CHARS}.")
    start, end = resolve_window(days, start, end, default_days=3)
    room_list = normalize_rooms(rooms)
    rows, capped = await _newest_rows(
        session,
        (Chat.room, Chat.username, Chat.message, Chat.created_at),
        _conditions(start, end, room_list, include_bots, include_commands),
        settings.MAX_SCAN_ROWS,
    )

    # Group by room, collapsing consecutive repeats of the same message by the same user.
    by_room: dict[str, list[str]] = defaultdict(list)
    counts: Counter[str] = Counter()
    last: dict[str, tuple[str, str, int]] = {}
    for row in rows:
        counts[row.room] += 1
        key = (row.username.lower(), row.message.strip().lower())
        prev = last.get(row.room)
        if prev and prev[:2] == key:
            repeats = prev[2] + 1
            line = by_room[row.room][-1]
            by_room[row.room][-1] = re.sub(r" \(x\d+\)$", "", line) + f" (x{repeats})"
            last[row.room] = (*key, repeats)
            continue
        last[row.room] = (*key, 1)
        by_room[row.room].append(_transcript_line(_as_utc(row.created_at), row.username, row.message))

    filters = []
    if not include_bots:
        filters.append("bot accounts")
    if not include_commands:
        filters.append("!commands")
    header = [
        f"Chat transcript {start:%Y-%m-%d %H:%M} → {end:%Y-%m-%d %H:%M} UTC. "
        "Lines are [MM-DD HH:MM UTC] user: message.",
        f"Excluded: {', '.join(filters) or 'nothing'}. IPs, emails and phone numbers are redacted.",
    ]
    if not rows:
        return "\n".join(header + ["", "No messages in this window."])

    total_messages = sum(counts.values())
    ordered_rooms = [room for room, _ in counts.most_common()]
    body_budget = max_chars - sum(len(h) + 1 for h in header) - 300  # room for notes
    total_chars = sum(len(line) + 1 for room in ordered_rooms for line in by_room[room])

    sections: list[str] = []
    kept_messages = 0
    for room in ordered_rooms:
        lines = by_room[room]
        room_chars = sum(len(line) + 1 for line in lines)
        heading = f"## #{room} ({counts[room]:,} messages)"
        budget = body_budget * room_chars / total_chars - len(heading) - 2 if total_chars > body_budget else room_chars
        sampled, kept = _sample_blocks(lines, max(int(budget), 0))
        kept_lines = sum(1 for line in sampled if not line.startswith("  … "))
        kept_messages += round(counts[room] * kept_lines / len(lines)) if lines else 0
        sections.append("\n".join([heading, *sampled]))

    notes = []
    if capped:
        notes.append(
            f"NOTE: Only the newest {settings.MAX_SCAN_ROWS:,} messages in the window were read; narrow the window."
        )
    if total_chars > body_budget:
        notes.append(
            f"NOTE: Sampled to fit {max_chars:,} chars: showing about {kept_messages:,} of {total_messages:,} messages "
            "as evenly spaced excerpts. Narrow the window, pick fewer rooms, or raise max_chars to see more."
        )
    output = "\n".join(header + notes) + "\n\n" + "\n\n".join(sections)
    if len(output) > max_chars:
        output = output[: max_chars - 30].rsplit("\n", 1)[0] + "\n  … [truncated] …"
    return output


async def get_activity(
    session: AsyncSession,
    rooms: Optional[Sequence[str]] = None,
    days: Optional[float] = 7,
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
    include_bots: bool = False,
    top_users: int = 10,
) -> Activity:
    """Message volume per room per day, busiest hours (UTC) and top chatters."""
    start, end = resolve_window(days, start, end, default_days=7)
    room_list = normalize_rooms(rooms)
    query = select(Chat.room, Chat.username, Chat.created_at).where(
        *_conditions(start, end, room_list, include_bots, include_commands=True)
    )
    per_day: dict[str, Counter[str]] = defaultdict(Counter)
    per_hour: dict[str, Counter[int]] = defaultdict(Counter)
    per_user: dict[str, Counter[str]] = defaultdict(Counter)
    for row in (await session.execute(query)).all():
        created = _as_utc(row.created_at)
        per_user[row.room][row.username] += 1
        if created:
            per_day[row.room][created.strftime("%Y-%m-%d")] += 1
            per_hour[row.room][created.hour] += 1

    activity = [
        RoomActivity(
            room=room,
            total_messages=sum(users.values()),
            per_day=[DailyCount(date=day, messages=n) for day, n in sorted(per_day[room].items())],
            busiest_hours_utc=[HourCount(hour_utc=h, messages=n) for h, n in per_hour[room].most_common(5)],
            top_chatters=[UserCount(username=u, messages=n) for u, n in users.most_common(top_users)],
        )
        for room, users in per_user.items()
    ]
    activity.sort(key=lambda item: item.total_messages, reverse=True)
    return Activity(start=start, end=end, rooms=activity)


def _term_counts(
    current: Counter[str], previous: Counter[str], current_stats: TermStats, previous_stats: TermStats, terms
) -> list[TermCount]:
    return [
        TermCount(
            term=term,
            count=current[term],
            previous_count=previous[term],
            rising=rising_score(current[term], previous[term], current_stats.messages, previous_stats.messages),
            rooms=sorted(current_stats.term_rooms[term]),
        )
        for term in terms
    ]


async def get_trending_terms(
    session: AsyncSession,
    rooms: Optional[Sequence[str]] = None,
    days: Optional[float] = 3,
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
    top_n: int = 40,
) -> Trending:
    """Most-discussed words, two-word phrases and link domains, plus what's rising versus the prior window."""
    if top_n < 1 or top_n > 200:
        raise QueryError("`top_n` must be between 1 and 200.")
    start, end = resolve_window(days, start, end, default_days=3)
    previous_start = start - (end - start)
    room_list = normalize_rooms(rooms)
    columns = (Chat.room, Chat.message)

    rows, truncated = await _newest_rows(session, columns, _conditions(start, end, room_list), settings.MAX_SCAN_ROWS)
    previous_rows, _ = await _newest_rows(
        session, columns, _conditions(previous_start, start, room_list), settings.MAX_SCAN_ROWS
    )
    now = TermStats().add_all((row.room, redact(row.message)) for row in rows)
    before = TermStats().add_all((row.room, redact(row.message)) for row in previous_rows)

    def ranked(counter: Counter[str]) -> list[str]:
        return [term for term, count in counter.most_common(top_n) if count >= MIN_TERM_COUNT]

    combined_now = now.terms + now.bigrams
    combined_before = before.terms + before.bigrams
    rising_candidates = [term for term, count in combined_now.items() if count >= max(MIN_TERM_COUNT, 5)]
    rising_candidates.sort(
        key=lambda term: (
            rising_score(combined_now[term], combined_before[term], now.messages, before.messages),
            combined_now[term],
        ),
        reverse=True,
    )

    return Trending(
        start=start,
        end=end,
        rooms=room_list,
        messages_scanned=now.messages,
        truncated=truncated,
        top_terms=_term_counts(now.terms, before.terms, now, before, ranked(now.terms)),
        top_phrases=_term_counts(now.bigrams, before.bigrams, now, before, ranked(now.bigrams)),
        rising_terms=_term_counts(combined_now, combined_before, now, before, rising_candidates[:top_n]),
        top_link_domains=[DomainCount(domain=d, count=n) for d, n in now.domains.most_common(min(top_n, 20))],
    )
