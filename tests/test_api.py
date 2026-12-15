"""End-to-end tests through the FastAPI app (REST + MCP) against the seeded SQLite table."""

import json
import re
from datetime import datetime, timedelta

import pytest

from chats import service

MCP_HEADERS = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18"}
ALLOWED_FIELDS = {"id", "room", "username", "message", "created_at"}


def _rpc(client, method, params=None, **kwargs):
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    return client.post("/mcp", json=body, headers={**MCP_HEADERS, **kwargs.pop("headers", {})}, **kwargs)


# --- Auth --------------------------------------------------------------------------------------


def test_health_is_public(client):
    response = client.get("/health", headers={"X-API-Key": ""})
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_index_is_public_and_lists_entry_points(client):
    response = client.get("/info", headers={"X-API-Key": ""})
    assert response.status_code == 200
    data = response.json()
    assert data["mcp"]["endpoint"] == "/mcp"
    assert data["docs"] == "/"
    assert "GET /rooms" in data["endpoints"]


def test_swagger_ui_at_root_is_public(client):
    response = client.get("/", headers={"X-API-Key": ""})
    assert response.status_code == 200
    assert "swagger-ui" in response.text
    schema = client.get("/openapi.json", headers={"X-API-Key": ""}).json()
    assert {"/rooms", "/trending", "/transcript", "/chats", "/activity"} <= set(schema["paths"])
    assert "/docs" not in schema["paths"]
    assert schema["components"]["securitySchemes"]["APIKeyHeader"]["name"] == "X-API-Key"


def test_docs_redirects_to_root(client):
    response = client.get("/docs", headers={"X-API-Key": ""}, follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["location"] == "/"


@pytest.mark.parametrize(
    "headers", [{"X-API-Key": ""}, {"X-API-Key": "wrong"}, {"X-API-Key": "", "Authorization": "Bearer wrong"}]
)
def test_rejects_missing_or_bad_keys(client, headers):
    assert client.get("/rooms", headers=headers).status_code == 401
    assert _rpc(client, "tools/list", headers=headers).status_code == 401


def test_accepts_bearer_and_rotated_keys(client):
    assert client.get("/rooms", headers={"X-API-Key": "", "Authorization": "Bearer rotated-key"}).status_code == 200


# --- REST --------------------------------------------------------------------------------------


def test_rooms_busiest_first_with_bots_by_default(client):
    rooms = client.get("/rooms", params={"days": 3}).json()["rooms"]
    assert [r["room"] for r in rooms] == ["gamma", "alpha", "beta"]
    alpha = next(r for r in rooms if r["room"] == "alpha")
    assert alpha["message_count"] == 14  # includes the BroiestBot reply
    rooms = client.get("/rooms", params={"days": 3, "include_bots": False}).json()["rooms"]
    alpha = next(r for r in rooms if r["room"] == "alpha")
    assert alpha["message_count"] == 13  # minus the BroiestBot reply (case-insensitive match)


def test_include_bots_defaults(client):
    expected = {"/rooms": True, "/chats": True, "/transcript": True, "/activity": False}
    paths = client.get("/openapi.json").json()["paths"]
    for path, default in expected.items():
        params = {p["name"]: p for p in paths[path]["get"]["parameters"]}
        assert params["include_bots"]["schema"]["default"] is default, path
    expected = {"list_rooms": True, "get_chats": True, "get_transcript": True, "get_activity": False}
    tools = {tool["name"]: tool for tool in _rpc(client, "tools/list").json()["result"]["tools"]}
    for name, default in expected.items():
        assert tools[name]["inputSchema"]["properties"]["include_bots"]["default"] is default, name


def test_chats_filters_redacts_and_returns_only_allowed_fields(client):
    page = client.get("/chats", params={"room": "alpha", "days": 3, "include_bots": False}).json()
    messages = [m["message"] for m in page["messages"]]
    assert all(set(m) == ALLOWED_FIELDS for m in page["messages"])
    assert "my ip is [ip] lol" in messages
    assert "mail me at [email]" in messages
    assert "call [phone] now" in messages
    assert not any(m.startswith("!") for m in messages)
    assert "Denver: 40F and sunny" not in messages
    assert "ancient history" not in messages
    assert not re.search(r"\d+\.\d+\.\d+\.\d+|@example\.com|867-5309", json.dumps(page))


def test_chats_defaults_last_3_days_with_bots_without_commands(client):
    page = client.get("/chats", params={"room": "alpha"}).json()
    messages = [m["message"] for m in page["messages"]]
    assert page["end"] and page["start"]
    span = datetime.fromisoformat(page["end"]) - datetime.fromisoformat(page["start"])
    assert span == timedelta(days=3)
    assert "who wants pizza tonight" in messages  # 50 hours old: inside 3 days, outside the old 1-day default
    assert "Denver: 40F and sunny" in messages  # bot reply included
    assert "!weather denver" not in messages  # command excluded
    assert "pizza once" not in messages  # 4 days old


def test_mcp_get_chats_has_same_defaults(client):
    tools = {t["name"]: t for t in _rpc(client, "tools/list").json()["result"]["tools"]}
    props = tools["get_chats"]["inputSchema"]["properties"]
    assert props["days"]["default"] == 3
    assert props["include_bots"]["default"] is True
    assert props["include_commands"]["default"] is False
    assert props["order"]["default"] == "desc"
    assert props["rooms"]["default"] == ["lmaolove2"]
    assert "start" not in props and "end" not in props


def test_chats_include_flags(client):
    page = client.get(
        "/chats", params={"room": "alpha", "days": 3, "include_bots": True, "include_commands": True}
    ).json()
    messages = [m["message"] for m in page["messages"]]
    assert "!weather denver" in messages
    assert "Denver: 40F and sunny" in messages


@pytest.mark.parametrize("order", ["desc", "asc"])
def test_chats_pagination_covers_everything_once(client, order):
    seen, cursor = [], None
    while True:
        params = {"room": "gamma", "days": 2, "limit": 250, "order": order}
        if cursor:
            params["cursor"] = cursor
        page = client.get("/chats", params=params).json()
        assert page["order"] == order
        seen += [m["id"] for m in page["messages"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert len(seen) == 600 == len(set(seen))
    assert seen == sorted(seen, reverse=order == "desc")


def test_chats_newest_first_by_default(client):
    page = client.get("/chats", params={"room": "gamma", "days": 2, "limit": 5}).json()
    assert page["order"] == "desc"
    assert page["messages"][0]["message"].startswith("message number 599 ")  # the newest message comes first
    older = client.get("/chats", params={"room": "gamma", "days": 2, "limit": 5, "cursor": page["next_cursor"]}).json()
    assert older["messages"][0]["message"].startswith("message number 594 ")  # cursor pages back in time


def test_chats_default_rooms_and_all_rooms(client):
    page = client.get("/chats").json()
    assert page["room"] == "lmaolove2"  # the configured default (no such room in the test data)
    assert page["count"] == 0
    page = client.get("/chats", params={"room": "*", "limit": 1000}).json()
    assert page["room"] is None
    assert {m["room"] for m in page["messages"]} == {"alpha", "beta", "gamma"}


def test_other_endpoints_default_rooms_and_all_rooms(client):
    assert client.get("/activity").json()["rooms"] == []  # default room has no test data
    assert client.get("/trending").json()["rooms"] == ["lmaolove2"]
    assert "## #" not in client.get("/transcript").text
    assert {r["room"] for r in client.get("/activity", params={"room": "*", "days": 30}).json()["rooms"]} == {
        "alpha",
        "beta",
        "gamma",
    }
    assert client.get("/trending", params={"room": "*"}).json()["rooms"] is None
    tools = {t["name"]: t for t in _rpc(client, "tools/list").json()["result"]["tools"]}
    for name in ("get_trending_terms", "get_transcript", "get_activity"):
        assert tools[name]["inputSchema"]["properties"]["rooms"]["default"] == ["lmaolove2"]


def test_chats_rejects_unknown_order(client):
    assert client.get("/chats", params={"order": "sideways"}).status_code == 422


def test_chats_search_and_username(client):
    page = client.get("/chats", params={"room": "*", "search": "PIZZA", "username": "Bob"}).json()
    assert [m["message"] for m in page["messages"]] == ["pizza with friends", "pizza pizza is life"]
    # LIKE wildcards in the search term are literal
    page = client.get("/chats", params={"room": "*", "search": "100%"}).json()
    assert [m["username"] for m in page["messages"]] == ["dave"]


def test_page_limit_is_3000(client):
    assert client.get("/chats", params={"room": "*", "limit": 3000}).status_code == 200
    assert client.get("/chats", params={"room": "*", "limit": 3001}).status_code == 422
    tools = {t["name"]: t for t in _rpc(client, "tools/list").json()["result"]["tools"]}
    assert tools["get_chats"]["inputSchema"]["properties"]["limit"]["maximum"] == 3000


def test_window_and_limit_validation(client):
    assert client.get("/chats", params={"days": 31}).status_code == 422
    assert client.get("/chats", params={"limit": 5000}).status_code == 422


def test_transcript_format_and_dedupe(client):
    response = client.get("/transcript", params={"room": "alpha", "days": 3})
    assert response.headers["content-type"].startswith("text/plain")
    text = response.text
    assert "## #alpha" in text
    assert re.search(r"^\[\d\d-\d\d \d\d:\d\d\] alice: who wants pizza tonight$", text, re.M)
    assert "bob: lol (x3)" in text
    assert "[ip]" in text and "192.168" not in text
    assert "Sampled" not in text


def test_transcript_includes_bots_by_default(client):
    text = client.get("/transcript", params={"room": "alpha", "days": 3}).text
    assert "BroiestBot: Denver: 40F and sunny" in text
    assert "Excluded: !commands." in text
    filtered = client.get("/transcript", params={"room": "alpha", "days": 3, "include_bots": False}).text
    assert "BroiestBot" not in filtered
    assert "Excluded: bot accounts, !commands." in filtered
    mcp = _rpc(client, "tools/list").json()["result"]["tools"]
    transcript_tool = next(tool for tool in mcp if tool["name"] == "get_transcript")
    assert transcript_tool["inputSchema"]["properties"]["include_bots"]["default"] is True


def test_transcript_is_newest_first(client):
    text = client.get("/transcript", params={"room": "gamma", "days": 2, "max_chars": 200_000}).text
    numbers = [int(n) for n in re.findall(r"message number (\d+) ", text)]
    assert len(numbers) == 600
    assert numbers == sorted(numbers, reverse=True)
    assert "newest first" in text.splitlines()[0]


def test_transcript_samples_when_over_budget(client):
    text = client.get("/transcript", params={"room": "gamma", "days": 2, "max_chars": 5000}).text
    assert len(text) <= 5000
    assert "NOTE: Sampled to fit 5,000 chars" in text
    assert "messages skipped" in text
    # Excerpts come from across the whole window, not just the start.
    assert "message number 0 " in text or "message number 1 " in text
    assert "message number 59" in text


def test_activity(client):
    rooms = client.get("/activity", params={"room": "alpha", "days": 3}).json()["rooms"]
    assert len(rooms) == 1
    alpha = rooms[0]
    assert alpha["total_messages"] == 13  # bots excluded by default
    assert alpha["top_chatters"][0] == {"username": "bob", "messages": 6}
    assert "BroiestBot" not in [c["username"] for c in alpha["top_chatters"]]
    assert sum(d["messages"] for d in alpha["per_day"]) == 13
    with_bots = client.get("/activity", params={"room": "alpha", "days": 3, "include_bots": True}).json()["rooms"][0]
    assert with_bots["total_messages"] == 14


def test_trending(client):
    data = client.get("/trending", params={"days": 3, "room": ["alpha", "beta"]}).json()
    top = {t["term"]: t for t in data["top_terms"]}
    assert top["pizza"]["count"] == 6
    assert top["pizza"]["previous_count"] == 1
    assert top["pizza"]["rooms"] == ["alpha"]
    assert "pizza" in [t["term"] for t in data["rising_terms"]]
    assert "tacos" not in [t["term"] for t in data["rising_terms"]]
    assert {"domain": "youtube.com", "count": 1} in data["top_link_domains"]


def test_trending_omits_bot_names(client):
    data = client.get("/trending", params={"days": 3, "room": "beta", "top_n": 200}).json()
    listed = [t["term"] for key in ("top_terms", "top_phrases", "rising_terms") for t in data[key]]
    # "broiestbot" is in 3 beta messages (enough to rank), so it would be listed without the bot-name filter.
    assert not [term for term in listed if "broiestbot" in term or "acleebot" in term]


def test_service_room_normalisation(call):
    assert service.normalize_rooms(["#alpha, beta", "alpha"]) == ["alpha", "beta"]
    page = call(service.get_chats, rooms=["#beta"], days=1)
    assert {m.room for m in page.messages} == {"beta"}


# --- MCP ---------------------------------------------------------------------------------------


def test_mcp_lists_read_only_tools(client):
    response = _rpc(client, "tools/list")
    assert response.status_code == 200
    tools = {tool["name"]: tool for tool in response.json()["result"]["tools"]}
    assert set(tools) == {"list_rooms", "get_trending_terms", "get_transcript", "get_chats", "get_activity"}
    assert all(tool["annotations"]["readOnlyHint"] for tool in tools.values())


def test_mcp_tool_call_and_error(client):
    result = _rpc(client, "tools/call", {"name": "get_transcript", "arguments": {"rooms": ["alpha"]}}).json()["result"]
    assert not result.get("isError")
    assert "bob: lol (x3)" in result["content"][0]["text"]

    result = _rpc(client, "tools/call", {"name": "get_chats", "arguments": {"days": 90}}).json()["result"]
    assert result["isError"]
    assert "at most 30 days" in result["content"][0]["text"]


# --- Environment-dependent auth ----------------------------------------------------------------


@pytest.mark.parametrize(
    "environment, status",
    [("development", 422), ("dev", 422), ("DEV", 422), ("production", 401), ("staging", 401)],
)
def test_api_key_only_required_outside_development(monkeypatch, environment, status):
    from starlette.testclient import TestClient

    from api import create_app
    from config import settings

    monkeypatch.setattr(settings, "ENVIRONMENT", environment)
    # No lifespan needed: an out-of-range window fails validation before any database access.
    response = TestClient(create_app()).get("/chats", params={"days": 31})
    assert response.status_code == status
