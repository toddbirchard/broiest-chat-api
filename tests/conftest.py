"""Test fixtures: an in-memory SQLite `chat` table seeded relative to "now", served through the real app."""

import os

# Environment variables take precedence over `.env`, so tests never touch the real database.
os.environ.update(
    {
        "SQLALCHEMY_DATABASE_URI": "sqlite+aiosqlite://",
        "SQLALCHEMY_DATABASE_PEM": "",
        "ENVIRONMENT": "test",
        "API_KEYS": "test-key,rotated-key",
        "BOT_USERNAMES": "BROIESTBOT,ACLEEBOT",
    }
)

from datetime import datetime, timedelta, timezone  # noqa: E402

import pytest  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

from api import create_app  # noqa: E402
from database import async_session, engine  # noqa: E402
from database.models import Base, Chat  # noqa: E402

API_KEY = "test-key"
NOW = datetime.now(timezone.utc).replace(tzinfo=None)


def _ago(**kwargs) -> datetime:
    return NOW - timedelta(**kwargs)


def seed_rows() -> list[Chat]:
    rows = [
        # alpha: current window (last 3 days)
        Chat(username="alice", room="alpha", message="who wants pizza tonight", created_at=_ago(hours=50)),
        Chat(username="bob", room="alpha", message="pizza pizza is life", created_at=_ago(hours=49)),
        Chat(username="alice", room="alpha", message="pineapple pizza debate again", created_at=_ago(hours=30)),
        Chat(username="carol", room="alpha", message="my ip is 192.168.1.20 lol", created_at=_ago(hours=29)),
        Chat(username="carol", room="alpha", message="mail me at carol@example.com", created_at=_ago(hours=28)),
        Chat(username="carol", room="alpha", message="call (555) 867-5309 now", created_at=_ago(hours=27)),
        Chat(username="bob", room="alpha", message="!weather denver", created_at=_ago(hours=26)),
        Chat(username="BroiestBot", room="alpha", message="Denver: 40F and sunny", created_at=_ago(hours=26)),
        Chat(username="bob", room="alpha", message="pizza with friends", created_at=_ago(hours=20)),
        Chat(
            username="dave",
            room="alpha",
            message="100% legit pizza https://www.youtube.com/watch?v=x",
            created_at=_ago(hours=10),
        ),
        Chat(username="bob", room="alpha", message="lol", created_at=_ago(hours=5)),
        Chat(username="bob", room="alpha", message="lol", created_at=_ago(hours=5)),
        Chat(username="bob", room="alpha", message="lol", created_at=_ago(hours=5)),
        Chat(username="alice", room="alpha", message="pizza forever", created_at=_ago(hours=1)),
        # beta: current window
        Chat(username="erin", room="beta", message="tacos are mid now", created_at=_ago(hours=12)),
        Chat(username="frank", room="beta", message="check https://x.com/foo/status/1", created_at=_ago(hours=11)),
        # people talking *about* the bots: their names must not show up as trending terms
        Chat(username="erin", room="beta", message="broiestbot is broken again", created_at=_ago(hours=10)),
        Chat(username="frank", room="beta", message="@BroiestBot roasted me", created_at=_ago(hours=9)),
        Chat(username="erin", room="beta", message="broiestbot jokes are acleebot tier", created_at=_ago(hours=8)),
        # previous window (3–6 days ago): tacos were the hot topic
        *[
            Chat(username="erin", room="beta", message=f"tacos tacos round {i}", created_at=_ago(days=4, minutes=i))
            for i in range(6)
        ],
        Chat(username="alice", room="alpha", message="pizza once", created_at=_ago(days=4)),
        # outside every default window
        Chat(username="old", room="alpha", message="ancient history", created_at=_ago(days=40)),
    ]
    # gamma: lots of chatter in the last day, to exercise transcript sampling and pagination
    rows += [
        Chat(
            username=f"user{i % 7}",
            room="gamma",
            message=f"message number {i} " + "x" * 60,
            created_at=_ago(hours=20, seconds=-i * 30),
        )
        for i in range(600)
    ]
    return rows


async def _seed() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_session() as session:
        session.add_all(seed_rows())
        await session.commit()


@pytest.fixture(scope="session")
def client():
    app = create_app()
    with TestClient(app) as test_client:
        # Seed on the app's own event loop: the in-memory SQLite connection lives there.
        test_client.portal.call(_seed)
        test_client.headers.update({"X-API-Key": API_KEY})
        yield test_client


@pytest.fixture(scope="session")
def call(client):
    """Run a `chats.service` coroutine function with a session, on the app's event loop."""

    def _call(fn, *args, **kwargs):
        async def runner():
            async with async_session() as session:
                return await fn(session, *args, **kwargs)

        return client.portal.call(runner)

    return _call
