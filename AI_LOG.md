# AI log

Tool: Claude Code (desktop app). I used it to plan, to write small step-by-step prompts, to
write code, and to review each step before I committed it. Every step was checked by running
the tests and the server, not only by reading the answer.

## 1. Making the implementation plan

**Asked:** read only the candidate pack (brief, the two starter files, `sample_events.jsonl`) and
write a step-by-step plan: requirements, bugs in the starters, problems in the data, small steps
with a check and a commit message each.

**Kept:** the requirement list, the starter bug list, and the data problems with line numbers
(malformed line 875, 30 duplicate rows, 14 millisecond timestamps, injections on lines 171 and 1064,
`<script>` on 1209). These became test cases.

**Changed:** the plan wanted a `backend/` folder and to delete my `WikiPulse/WikiPulseBackend`
folder; I kept my folders. I also kept the plan out of the first commit (`.gitignore`), so the
history starts with the starter files exactly as given.

## 2. Fixing the starter instead of rewriting it

**Asked:** fix the bugs in `stream_client.py` by editing the file in place, not starting over:
async `httpx` instead of blocking `requests`, logged errors instead of `except: pass`, one queue per
browser, reconnect with `Last-Event-ID`, `lifespan`, CORS.

**Kept:** all of it, as its own commit (`02`), so the diff shows each starter bug being fixed.

**Checked:** ran the server against the live stream with two WebSocket clients, closed one, and
confirmed the other kept receiving edits and `/health` answered instantly.

## 3. The AI was wrong: a flaky WebSocket test

**Asked:** tests for the new "a late browser gets the last 50 edits, flags, summary and stats" feature.

**What happened:** the AI wrote a full round-trip test with Starlette's `TestClient`. It passed when
run alone, but the whole suite failed about 1 run in 6 with a `CancelledError`. The test client
cancels the handler as the test ends, which races with our sender/receiver tasks.

**Rejected:** a test that sometimes fails is worse than no test. **Changed to:** a deterministic test
of `hello_messages()` (the order and content of what a new browser gets), plus a manual check of the
real WebSocket against uvicorn. The reason is written at the top of `tests/test_websocket.py`.

## 4. The AI was wrong: suspicious edits silently not flagged

**Asked:** sync the vandalism feature with an earlier AI-built version of this project.

**What happened:** in that version, when 5 LLM reviews were already running, a new suspicious edit
was skipped completely, so it was never flagged. Then, in the first fix, the "in flight" counter was
only increased when the task started, so a burst of edits in one go could pass the limit.

**Changed:** over the limit the edit is still flagged with the rules' reasons (just no LLM review),
and the counter is increased when the task is created. Both are covered by the code in
`services/pipeline.py`.

## 5. A new feature quietly breaking an old rule

**Asked:** add a 10-minute "edits per minute" series for the sparkline.

**What happened:** the stats only kept the last 5 minutes (the top-10 window), so a 10-minute series
would have shown 5 minutes of data and 5 empty ones. One existing test also checked that
5-minute-old events were thrown away.

**Changed:** the stats now keep 10 minutes but the top 10 and per-wiki counts still use 5. I updated
that test to say what it now means, and added tests for the series and the per-wiki counts.

## What I did not use AI for

- **Splitting the work and committing.** I decided the steps, kept each step small, reviewed the
  result of every step myself and wrote the commit messages. I did not let the AI commit work I had
  not checked.
- **Placing the starter files.** I put `stream_client.py`, `LiveFeed.tsx` and `sample_events.jsonl`
  into the repos by hand, unchanged, so the first commit shows exactly what was given.
- **The project's shape.** I chose the folder layout, to keep the implementation plan out of git,
  and to split the back end and the front end into two repositories so each can be shared alone.
- **Rejecting suggestions.** When the AI wanted to delete my folders or rename the data fields to
  match an older version, I said no; I only accepted changes I could explain.
- **The final check.** I ran the back end and the dashboard myself and checked the panels,
  the wiki filter and the vandalism flags before submitting.
