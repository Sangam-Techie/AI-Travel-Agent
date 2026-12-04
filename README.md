# AI Travel Agent

[![CI](https://github.com/Sangam-Techie/AI-Travel-Agent/actions/workflows/ci.yml/badge.svg)](https://github.com/Sangam-Techie/AI-Travel-Agent/actions/workflows/ci.yml)

A multi-user travel assistant. An LLM agent (hand-written tool-calling loop, no agent framework)
searches live flights and weather, remembers your conversations in PostgreSQL, and can save trips to
your account. Built with FastAPI, async SQLAlchemy, Alembic, JWT auth, Docker and GitHub Actions.

**Live demo:** [app](https://ai-travel-agent-zp3u.onrender.com) · [API docs](https://ai-travel-agent-zp3u.onrender.com/docs)
(free hosting: the first request after idle can take ~1 minute to wake up)

## Features

- **Agent loop built from scratch**: the model decides when to call a tool and when to answer; capped iterations, tool errors are fed back to the model instead of crashing the request.
- **Four live-data tools**: airport lookup (offline dataset), flight search (Google Flights via SerpApi), current weather and 5-day forecast (OpenWeatherMap).
- **A tool that changes state**: `save_itinerary` writes a trip to the database, bound to the logged-in user (the model never supplies a user id), idempotent, and only used when the user asks.
- **Accounts and security**: register/login, argon2id password hashing, short-lived JWTs, every conversation query scoped by `user_id`, per-user `/chat` rate limit and per-account login throttling.
- **Persistent memory**: messages, tool calls, results and traces are stored in PostgreSQL, so history survives restarts and the API holds no per-user state in memory.
- **Validated tool calls**: the model's JSON arguments are validated and coerced with Pydantic before any external API is touched; invalid calls get a precise error the model can correct.
- **Observability**: every model step, tool call, result, error and tool latency is stored in `agent_traces` and shown in the UI's trace drawer.
- **Chat UI with your history**: log in or register in the browser, reopen or delete past conversations, and see or delete the trips the agent saved for you (a single static page, no build step).
- **MCP server**: the same tools are exposed over the Model Context Protocol (see below).
- **Evaluation harness**: 23 labelled prompts that measure tool-selection and argument accuracy, latency and token use.

## Architecture

```mermaid
flowchart LR
    UI[Browser UI<br/>static/index.html] -->|JWT| API[FastAPI]
    API --> AUTH[Auth + rate limits]
    API --> AGENT[Agent loop]
    AGENT -->|chat completions| LLM[Groq LLM]
    AGENT --> TOOLS{Tools}
    TOOLS --> FLT[SerpApi Google Flights<br/>flights, cached, daily cap]
    TOOLS --> APT[airportsdata<br/>offline airport lookup]
    TOOLS --> OWM[OpenWeatherMap<br/>weather, cached]
    TOOLS --> SAVE[save_itinerary]
    API <--> DB[(PostgreSQL)]
    SAVE --> DB
    MCP[MCP server<br/>flights + weather only] --> FLT
    MCP --> APT
    MCP --> OWM
```

One `POST /chat` request:

1. Authenticate the JWT, rate-limit the user, load (or create) the conversation **owned by that user**.
2. Load the stored history, then release the database connection (it must not stay open during a multi-second LLM call).
3. Run a fresh agent on top of that history: model call, validated tool calls, repeat until it answers or hits the iteration cap.
4. Save only what this turn added (messages, tool calls and results, traces with per-tool latency).

## API

All routes except `/health`, `/auth/register` and `/auth/login` need `Authorization: Bearer <token>`.
Interactive docs at `/docs`.

| Method | Path | Purpose |
|---|---|---|
| POST | `/auth/register` | Create an account |
| POST | `/auth/login` | Get an access token |
| GET | `/auth/me` | Current user |
| POST | `/chat` | Send a message (omit `session_id` to start a conversation) |
| GET | `/conversations` | My conversations, newest first |
| GET | `/history/{session_id}` | Messages of one conversation |
| GET | `/traces/{session_id}` | The agent's step-by-step log |
| POST | `/reset/{session_id}` | Clear a conversation's messages |
| DELETE | `/session/{session_id}` | Delete a conversation |
| GET | `/itineraries` | Trips the agent saved for me |
| DELETE | `/itineraries/{itinerary_id}` | Delete a saved trip |
| GET | `/health` | Liveness and database check |

## Quick start

You need three free API keys: [Groq](https://console.groq.com/), [SerpApi](https://serpapi.com/)
(free plan: 250 searches a month) and [OpenWeatherMap](https://openweathermap.org/api).

```bash
git clone https://github.com/Sangam-Techie/AI-Travel-Agent.git
cd AI-Travel-Agent
cp .env.example .env        # then fill in the three API keys and JWT_SECRET (openssl rand -hex 32)
```

**With Docker** (Postgres + API, migrations run automatically):

```bash
docker compose up --build
```

**Without Docker for the API** (Postgres still in Docker):

```bash
docker compose up -d db
uv sync
uv run alembic upgrade head
uv run uvicorn src.api.server:app --reload
```

Open http://localhost:8000, register, and ask for flights or weather.

## Configuration

| Variable | Required | Default | Notes |
|---|---|---|---|
| `GROQ_API_KEY` | yes | | LLM provider |
| `SERPAPI_API_KEY` | yes | | Flights (SerpApi Google Flights) |
| `FLIGHT_SEARCHES_PER_DAY` | no | `8` | Daily cap on SerpApi calls (8 a day stays under the free 250 a month); `0` removes the cap |
| `OPENWEATHER_API_KEY` | yes | | Weather |
| `JWT_SECRET` | yes | | 32+ characters, the app refuses to start otherwise |
| `ALLOWED_ORIGINS` | yes | | JSON list, e.g. `["http://localhost:8000"]` |
| `DATABASE_URL` | no | local compose Postgres | `postgres://` and `?sslmode=require` URLs (Render, Neon) are normalised for asyncpg |
| `GROQ_MODEL` | no | `llama-3.3-70b-versatile` | |
| `MAX_AGENT_ITERATIONS` | no | `5` | Tool-call rounds per message |
| `RATE_LIMIT_CHAT_PER_MINUTE` | no | `20` | Per user |
| `RATE_LIMIT_LOGIN_PER_MINUTE` | no | `10` | Per IP + email |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | no | `60` | |

## Testing and CI

```bash
uv run ruff check .
uv run pytest
```

GitHub Actions runs both on every push and pull request. Tests need no network, no API keys and no
Postgres: the LLM is a scripted fake, SerpApi/OpenWeather are mocked with `respx`, and the database is
SQLite with foreign keys enforced. Migrations are checked separately against real PostgreSQL
(`alembic upgrade head`, `downgrade -1`, `alembic check`).

What is covered: the agent loop (tool calls, unknown tools, bad arguments, iteration cap, LLM outage),
the tool parsers (sorting, tagging, date validation, empty results, retries on 5xx), the daily search cap, auth,
**cross-user isolation on every conversation and itinerary route**, rate limiting, caching, and the MCP server over a real stdio subprocess.

## Evaluation

`evals/` measures how well the model picks tools. It runs the **real model** against **stubbed** flight
and weather tools, so it is cheap and independent of API quota. 23 prompts cover current weather,
forecasts, airport lookup, flights, ambiguous cities (should look up airports first), no-tool questions
(should not call any tool), missing information and multi-tool requests.

```bash
uv run python -m evals.run_eval --runs 3 --out evals/RESULTS.md
```

The report gives overall pass rate, tool-selection accuracy, argument accuracy, p95 latency, LLM calls
and tokens per prompt, a per-category breakdown, and every failure with the tools actually called.
Latest results: [evals/RESULTS.md](evals/RESULTS.md).

The harness is itself tested: a scripted "oracle" model must score 100%, a model that never calls
tools must fail every case that needs one, and an LLM outage counts as a failure rather than a pass.

## MCP server

The tools are also available to any MCP client (Claude Desktop, Claude Code, IDEs):

```bash
uv run python -m src.mcp_server
```

Claude Desktop configuration:

```json
{"mcpServers": {"travel": {
  "command": "uv",
  "args": ["run", "--directory", "/absolute/path/to/AI-Travel-Agent", "python", "-m", "src.mcp_server"]
}}}
```

It reads the same `.env` as the API. The in-app agent and the MCP server share the same argument
validation and weather cache.

## Design decisions and trade-offs

- **Hand-written agent loop instead of LangChain/LangGraph.** About 200 lines, fully testable with a fake model, and every step is visible. A framework earns its place once there is branching, human approval or long-running state; this agent does not need it yet.
- **Stateless API, history in PostgreSQL.** A fresh agent is built for each request from stored messages. This survives restarts and allows several instances; the cost is one query to load history per message.
- **The DB connection is released before the LLM call.** Otherwise a few slow model calls would exhaust the connection pool.
- **Ownership is part of the SQL query**, not an `if` afterwards, so no route can forget it. Someone else's conversation and a missing one both return 404.
- **The model never supplies a user id.** `save_itinerary` is bound to the authenticated user when the agent is built.
- **Pydantic validation of model-generated arguments.** LLMs send `"2"` for `2` and invent fields; validating before the API call gives the model a readable error to retry with.
- **Only successful tool results are cached**, so a transient upstream error is never remembered.
- **Migrations with Alembic**, generated from the models and verified on PostgreSQL; the container applies them before starting.
- **SQLite in tests, PostgreSQL in production.** Fast and dependency-free; the PostgreSQL-specific parts (JSONB, migrations) are checked separately.

## Known limitations

- **Rate-limit counters live in process memory.** With several API instances the effective limit multiplies; use Redis then.
- **The JWT is stored in `localStorage`**, readable by any script on the page. The UI escapes all model output; an httpOnly cookie is the stronger option.
- **No refresh tokens or password reset.** Tokens expire after an hour and the user logs in again.
- **Responses are not streamed**; the user waits for the full answer.
- **Conversation history is replayed in full** with every request. Long chats would need truncation or summarisation.
- **Two simultaneous requests to the same conversation can interleave their messages**: both load the same history, then both append. Fixing it needs a row lock (`SELECT ... FOR UPDATE`) or a version check; the UI sends one message at a time, so it does not show up in normal use.
- **Flight data comes from a third-party service** that reads Google Flights; it is not an airline-authorised booking API. Prices are indicative and not guaranteed, identical searches are cached for 15 minutes, and the app stops calling the provider after `FLIGHT_SEARCHES_PER_DAY` searches a day (cached answers still work).
- **Round-trip prices cover the whole trip**, but only the outbound flight is described in the results.
- **A failed agent run leaves an empty conversation row.**
- **The MCP server needs the full `.env`**, even though it only uses the flight and weather keys.

## Project structure

```
src/
  api/        FastAPI app, routes, schemas, settings, rate limiting
  agents/     agent loop (base_agent.py) and the travel agent's prompt and tools
  tools/      flight provider (SerpApi), offline airport lookup, daily budget, OpenWeather tools, TTL cache, argument schemas, save_itinerary
  db/         SQLAlchemy models, async session, repository (all conversation queries)
  auth/       password hashing, JWT, current-user dependency
  llm_client.py   Groq client with retry on 429/5xx
  mcp_server.py   MCP server exposing the tools
alembic/      database migrations
evals/        tool-selection evaluation (cases, scoring, runner)
tests/        pytest suite
static/       single-file chat UI (login, chat, conversation list, saved trips, trace log)
scripts/      manual check of the live APIs (needs real keys)
```

## Deployment

`render.yaml` deploys the API to Render and runs `alembic upgrade head` before starting.
Create a free PostgreSQL database (for example on [Neon](https://neon.tech)), then set `DATABASE_URL`,
the API keys and `ALLOWED_ORIGINS` in the Render dashboard. `JWT_SECRET` is generated automatically.

## License

MIT
