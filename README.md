# WikiPulse — back end

A live dashboard of Wikipedia edits: edits per minute, the top 10 pages of the last 5 minutes,
a live feed with a wiki filter, an AI "Pulse" summary of what is trending, and vandalism flags
with a short reason.

This repo is the **back end** (Python, FastAPI). The React dashboard is in
**[WikiPulseFrontend](https://github.com/M-Umar-Kiani/WikiPulseFrontend)**.
How AI tools were used while building both is in [AI_LOG.md](AI_LOG.md).

```
Wikimedia SSE ─┐                                            ┌─ edit     (each edit)
  or           ├─► clean ─► de-dup ─► rolling stats ─► Hub ─┼─ stats    (every 1 s)   ─► WebSocket ─► browser
sample .jsonl ─┘                │                           ├─ flag     (suspicious edits)
  (replay)                      └─► rules ─► LLM review? ───┘─ summary  (every 30 s, LLM or template)
```

## Run it (Windows / PowerShell)

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt

$env:WIKIPULSE_SOURCE = "replay"        # or "live" for the real Wikimedia stream
$env:WIKIPULSE_REPLAY_SPEED = "10"      # replay 10x faster than real time
# $env:ANTHROPIC_API_KEY = "..."        # optional: turns on the AI features
.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

Then start the dashboard from the [frontend repo](https://github.com/M-Umar-Kiani/WikiPulseFrontend)
and open http://localhost:5173.

- `GET  http://localhost:8000/health` — source, connected browsers, edits seen, flags, whether the LLM is on
- `POST http://localhost:8000/api/summary` — make a new Pulse summary now
- `WS   ws://localhost:8000/ws` — the live messages (below)

Tests: `.venv\Scripts\python -m pytest -q` (69 tests, no network or API key needed).

| Setting | Default | Meaning |
|---|---|---|
| `WIKIPULSE_SOURCE` | `replay` | `replay` plays `sample_events.jsonl`; `live` reads Wikimedia |
| `WIKIPULSE_REPLAY_FILE` | `sample_events.jsonl` | file to replay |
| `WIKIPULSE_REPLAY_SPEED` | `1` | 1 = real time, 10 = ten times faster |
| `WIKIPULSE_MODEL` | `claude-haiku-5-5` | model for the AI features |
| `ANTHROPIC_API_KEY` | – | without it, flags use the rules only and the summary uses a template |

The browser origin `http://localhost:5173` is allowed by CORS (the Vite dev server).

### WebSocket messages

```
{"type": "edit",    "data": Edit}                    one per edit / new page
{"type": "flag",    "data": Flag}                    for suspicious edits
{"type": "summary", "data": {"text", "source", "at"}}  every 30 s
{"type": "stats",   "data": {edits_per_minute, top_pages, series, wikis, ...}}  every second
```

A browser that connects late first gets the last 50 edits, the last 50 flags, the current
summary and the stats. Shapes are documented in `app/core/models.py`.

## Layout

```
app/
├── main.py              FastAPI app, CORS, background tasks (started as the starter's stream_client.py)
├── config.py            all settings
├── api/routes.py        GET /health, POST /api/summary, WebSocket /ws
├── core/                pure logic, no network
│   ├── models.py        shapes of Edit, Flag, Summary
│   ├── parsing.py       raw JSON -> clean edit, de-duplication
│   └── stats.py         rolling stats on event time
├── sources/wikimedia.py live SSE stream (reconnect, Last-Event-ID) and sample-file replay
└── services/
    ├── pipeline.py      source -> clean -> de-dup -> stats -> browsers; flags; timed loops
    ├── broadcaster.py   Hub: one bounded queue per browser
    ├── vandalism.py     rules on every edit -> optional LLM review
    ├── summary.py       Pulse summary (LLM or template)
    └── llm_client.py    Claude client, or None without a key
tests/                   parsing, stats, vandalism, summary, endpoints (fake LLM)
sample_events.jsonl      copy of the recording from the candidate pack
```

## Decisions

- **WebSocket**, as in the starter. One socket per browser carries all four message types.
- **Stats use event time, not the wall clock.** "Now" is the newest event time seen. The same code
  works live, in replay at any speed, and in tests; late events still count if inside the window.
- **What counts as an edit:** `type` is `edit` or `new`. `log` and `categorize` events are not page
  edits, so they are not counted or shown. Bots are included.
- **Windows:** edits per minute = the last 60 s; top 10 = `(wiki, title)` over the last 300 s
  (same title on two wikis counts separately; ties sorted by name); per-minute series = last 10 minutes.
- **De-duplication** by `meta.id` (falls back to `id`) with a bounded LRU of 10,000 ids, because the
  stream can repeat events after a reconnect and the sample has repeats up to ~80 s apart.
- **Replay** moves timestamps so the first pass starts "now" and keeps the gaps between events;
  each later pass continues after the previous one with `#<pass>` added to ids. Otherwise the
  second pass would be all duplicates and too old for the stats.
- **One bounded queue per browser.** When a browser falls behind, its oldest messages are
  dropped; a slow or dead browser never slows the stream reader or the others.
- **Vandalism is rules first, LLM second.** Cheap rules run on every edit; only flagged edits go to the
  LLM, at most 5 at a time. Over that limit an edit is still flagged with the rules' reasons.
- **Prompt-injection safety.** Comments go to the LLM inside `<edit>` tags, described as untrusted
  data; the answer must be JSON and is validated; the LLM can never lower an injection or
  HTML/script flag. The Pulse summary prompt gets only numbers and page titles, never comments.
- **Works without a key.** Every AI feature has a fallback, so the demo never depends on the API.
- **Small model** (`claude-haiku-5-5`): the assessment key has a spending limit.

### Assumptions

- Events without a title, wiki or any timestamp can't be counted or shown, so they are dropped.
- An event without a user is kept as `(unknown)` and flagged.
- Comments are untrusted: the dashboard shows them as text only, never as HTML.

## Problems found in `sample_events.jsonl`

2,000 lines, 2026-11-18 10:00–10:12 UTC. Replay loads it as: 1,965 kept, 30 duplicates,
4 invalid, 1 bad JSON.

| Problem | Where | Handling |
|---|---|---|
| Truncated JSON | line 875 | skipped and counted, never crashes |
| 30 duplicate rows (29 events, one appears 3 times) | e.g. 1064 / 1173 | LRU de-dup by `meta.id` |
| 14 timestamps in milliseconds | e.g. line 49 | `> 10^11` → divide by 1000 |
| 3 events without `timestamp` | 813, 1211, 1669 | use `meta.dt` |
| missing `title` (3), `wiki` (1) | e.g. 226, 986 | dropped |
| missing `user` (2) | 395, 1777 | kept as `(unknown)` and flagged |
| missing `meta` (1), `length` (1) | 1974, 650 | id from `id`; size change unknown |
| events up to 77 s out of order | e.g. 127 | event-time windows accept late events |
| prompt injection in comments | 171, 1064 | flagged `high`; LLM can't clear it |
| `<script>` / `<img onerror>` in comments | 1209, 1730 | flagged `high`; text only in the UI |
| `log` / `categorize` events | 237 rows | not counted as edits |
| UTF-8 text (`café`) | 470 | files opened with `encoding="utf-8"` (Windows default would garble it) |
| traffic spike around 10:06 | – | good moment for the demo |

## Bugs fixed in the starter `stream_client.py`

| Bug | Effect | Fix |
|---|---|---|
| blocking `requests` inside `async` | froze the whole server: `/health` and new WebSockets hung | async `httpx` streaming |
| no timeout / status check | a dead connection hung forever; error pages read as data | timeouts, `raise_for_status` |
| no reconnect | the dashboard went quiet after the first network blip | backoff + jitter, resume with `Last-Event-ID` |
| bare `except: pass` | hid every error | specific exceptions, logged |
| sends awaited one by one in the reader | one slow browser slowed everyone; one failure skipped the rest | per-browser queue + sender task |
| dead sockets never removed | errors on every event | removed in `finally` |
| `create_task` result not kept | task could be garbage-collected | kept and cancelled on shutdown |
| `@app.on_event` (deprecated) | no clean shutdown | `lifespan` |
| raw events forwarded | junk, duplicates and `log` events in the feed | clean → de-dup → stats → typed messages |
| plain `uvicorn` in the run note | no WebSocket library | `uvicorn[standard]` |
| no CORS | the Vite dev server can't call the API | CORS for `http://localhost:5173` |

## What I would do with more time

- A per-minute and daily cap on LLM calls, and a cache by edit id (today there is only the
  "5 at a time" limit).
- Send the actual diff to the LLM, not just the size change, for better vandalism reasons.
- Keep stats in Redis or SQLite so a restart doesn't lose them.
- Server-side wiki filter for the stats, not only the feed.
- Contact details in the User-Agent, as Wikimedia's policy asks.
- Docker / docker-compose, one end-to-end UI test, and a deployed demo.
