# Broiest Chat API

Read-only access to BroiestBot's Chatango chat logs (`broiestbot.chat`), shaped for LLMs. Use it to find out
what chat has been talking about over the last few days, for example to come up with meme ideas.
One FastAPI app serves both a **REST API** and an **MCP endpoint** (`/mcp`), and both require an API key.

## Privacy

- The `chat` table holds no IP or geo data. That data lives in the separate `user` table, which this app never queries.
- Message text is scrubbed before it leaves the service: IPv4/IPv6 → `[ip]`, emails → `[email]`, phone numbers → `[phone]`.
- Responses only ever contain `id, room, username, message, created_at`. Usernames are real.
- `!command` messages are excluded by default. Bot accounts (`BOT_USERNAMES`) are included by default
  (`include_bots=false` drops them), so bot replies show up next to the messages that triggered them. Two exceptions:
  `/activity` / `get_activity` excludes bots by default (`include_bots=true` adds them) so the chatter counts reflect
  people, and `/trending` / `get_trending_terms` always ignores bot messages and never counts bot names as terms.
- Recommended: connect as a MySQL user that has only `SELECT ON broiestbot.chat`.

## Setup

```bash
make devinstall   # or: make install (from requirements.txt)
make dev          # http://localhost:9400 (Swagger UI) with reload
make run          # 4 workers
```

`.env` keys: 
- `SQLALCHEMY_DATABASE_URI`
- `SQLALCHEMY_DATABASE_NAME`
- `SQLALCHEMY_DATABASE_PEM` (the CA cert, as inlinePEM or a file path)
- `API_KEYS` (comma-separated, so keys can be rotated)
- `ENVIRONMENT`

 Optional:
- `BOT_USERNAMES`
- `DEFAULT_CHAT_ROOMS` (`lmaolove2`: rooms every endpoint except `/rooms` reads when no room is given)
- `MAX_WINDOW_DAYS` (30)
- `MAX_SCAN_ROWS` (50000)
- `DB_POOL_SIZE`

**Swagger UI** is served at `/` (and `/docs` redirects there). Click **Authorize**, paste a key, and try any
endpoint. A JSON overview of the service is at `/info`.

Authenticate with `X-API-Key: <key>` or `Authorization: Bearer <key>`. `/`, `/docs`, `/openapi.json`, `/info` and
`/health` are public so the docs can load; every data endpoint and `/mcp` need a key. With `ENVIRONMENT=development` (or `dev`) **no key is required at
all**, for local use only. If `ENVIRONMENT` is unset, it defaults to `production` and keys are enforced.

## Endpoints / MCP tools

Every capability is both a REST endpoint and an MCP tool. All times are UTC. Every window is the last `days` days
(up to now), and may span at most 30 days.

| MCP tool | REST | What it gives you |
|---|---|---|
| `list_rooms` | `GET /rooms?days=7` | Active rooms, busiest first, with message and user counts |
| `get_trending_terms` | `GET /trending?days=3&room=…&top_n=40` | Top words, two-word phrases and link domains, plus **rising** terms compared with the previous window. Bot names (`BOT_USERNAMES`) are never counted as terms |
| `get_transcript` | `GET /transcript?days=3&room=…&max_chars=60000` | Compact text, `[MM-DD HH:MM] user: message`, grouped by room, newest first. Bot messages included by default (`include_bots=true`). Repeated messages are collapsed. If the text runs over `max_chars`, it is sampled into evenly spaced excerpts |
| `get_chats` | `GET /chats?days=3&room=…&search=…&username=…&limit=200&cursor=…&order=desc` | Structured messages, **newest first**, paged back in time with `next_cursor` (`order=asc` for oldest first). Defaults: last 3 days, bot messages included (`include_bots=true`), `!commands` excluded (`include_commands=false`) |
| `get_activity` | `GET /activity?days=7&room=…` | Per-day counts, busiest hours, top chatters |

Every endpoint that takes `room` defaults to `lmaolove2` (`DEFAULT_CHAT_ROOMS`); pass `room=*` (MCP: `rooms: ["*"]`)
for every room. To pass several rooms in REST, repeat `room=`. Comma-separated values also work.

## Connecting an LLM

Claude Code:

```bash
claude mcp add --transport http broiest-chat https://<host>/mcp --header "X-API-Key: <key>"
```

Then ask: *"What has chat been talking about over the last 3 days? Suggest some meme ideas."*

Any other MCP client can use the streamable-HTTP endpoint at `/mcp` (stateless, JSON responses). Clients without
MCP can call the REST endpoints, which are described in `/openapi.json`.

### OpenAI clients

The examples below read the key from an environment variable:

```bash
export BROIEST_CHAT_API_KEY=<a key from API_KEYS>
```

Every tool is read-only, so you can safely skip OpenAI's tool-call approval prompts (`require_approval: "never"`).

#### Responses API (hosted MCP tool)

OpenAI's servers make the MCP calls, so `/mcp` has to be reachable from the internet. `localhost` won't work. Point
it at the deployed host, use OpenAI's
[Secure MCP Tunnel](https://developers.openai.com/api/docs/guides/tools-connectors-mcp) (`tunnel_id` instead of
`server_url`), or use a tunnel such as `cloudflared` or `ngrok`.

> **If you tunnel a local server, don't run it with `ENVIRONMENT=development`**, which turns API-key auth off.
> Use `ENVIRONMENT=staging` or `production` so the tunnel URL still needs a key.

```python
import os

from openai import OpenAI

client = OpenAI()
response = client.responses.create(
    model="gpt-6.3-astra",  # any model that supports the MCP tool
    tools=[
        {
            "type": "mcp",
            "server_label": "broiest_chat",
            "server_description": "Chatango chat logs: active rooms, trending topics, transcripts.",
            "server_url": "https://<host>/mcp",
            # Sent as `Authorization: Bearer <key>`. OpenAI doesn't store it, so send it on every request.
            "authorization": os.environ["BROIEST_CHAT_API_KEY"],
            "require_approval": "never",
        }
    ],
    input="What has chat been talking about over the last 3 days? Suggest five meme ideas.",
)
print(response.output_text)
```

`response.output` also has an `mcp_list_tools` item (the tools OpenAI found) and one `mcp_call` item per tool call,
which is handy for seeing which tools the model used. Add `"allowed_tools": ["get_trending_terms", "get_transcript"]`
to limit which tools the model can see.

#### OpenAI Agents SDK (Python)

`pip install openai-agents`. The SDK connects to the MCP server from your own machine, so a local server works too:

```python
import asyncio
import os

from agents import Agent, Runner
from agents.mcp import MCPServerStreamableHttp


async def main() -> None:
    async with MCPServerStreamableHttp(
        name="broiest-chat",
        params={
            "url": "http://localhost:9400/mcp",  # or https://<host>/mcp
            "headers": {"X-API-Key": os.environ.get("BROIEST_CHAT_API_KEY", "")},  # not needed in development
            "timeout": 30,
        },
        cache_tools_list=True,
    ) as broiest_chat:
        agent = Agent(
            name="Meme scout",
            instructions="Use the chat tools to find what chat is talking about, then suggest meme ideas.",
            mcp_servers=[broiest_chat],
        )
        result = await Runner.run(agent, "What has chat been talking about over the last 3 days?")
        print(result.final_output)


asyncio.run(main())
```

To have OpenAI make the calls instead of your machine, use `HostedMCPTool(tool_config={...})` with the same
`tool_config` as the Responses API example above. The same internet-reachability rule then applies.

#### Codex CLI

Add the server to `~/.codex/config.toml`:

```toml
[mcp_servers.broiest-chat]
url = "http://localhost:9400/mcp"           # or https://<host>/mcp
bearer_token_env_var = "BROIEST_CHAT_API_KEY"  # leave out against a development server
```

#### ChatGPT (chatgpt.com)

Not supported as-is. ChatGPT connects to remote MCP servers through plugins that authenticate with OAuth, and this
server only supports API keys.

## Development

```bash
make test     # pytest + coverage, against an in-memory SQLite table (never the real DB)
make format   # isort + black
make lint
scripts/smoke_test.sh http://localhost:9400 <key>   # against any server that requires a key
```

**CI** (`.github/workflows/ci.yml`) runs on pushes to `main`/`master`, on every pull request, and on demand. It
needs no secrets.

- **Lint & validate:** black, isort, flake8. Also checks that `poetry.lock` matches `pyproject.toml` and that
  `requirements.txt` matches the lock. If that last check fails, run `make update` and commit the result.
- **Tests:** pytest with coverage on Python 3.12 and 3.14.
- **Boot & smoke test:** installs from `requirements.txt` exactly as `make install` does, starts the server in
  production mode, and runs `scripts/smoke_test.sh`.

Layout: `chats/service.py` holds every query (REST and MCP both call it), `chats/scrub.py` the redaction,
`chats/topics.py` the term counting, `api/` the FastAPI routes, MCP tools and auth middleware.
