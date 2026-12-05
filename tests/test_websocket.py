"""What a new browser gets first, and the HTTP endpoints. TestClient is used without
`with`, so the background source, stats and summary tasks don't start.

The full WebSocket round trip is not tested here: Starlette's TestClient cancels the
handler when the test leaves the `with` block, which races with our sender/receiver
tasks and makes such a test flaky. It is checked by hand against uvicorn instead."""

from fastapi.testclient import TestClient

import stream_client


def test_new_browser_gets_recent_edits_flags_summary_and_stats(monkeypatch):
    monkeypatch.setattr(stream_client, "recent_edits", stream_client.deque(
        [{"id": "new"}, {"id": "old"}], maxlen=50))  # newest first
    monkeypatch.setattr(stream_client, "recent_flags", stream_client.deque(
        [{"edit_id": "old"}], maxlen=50))

    messages = stream_client.hello_messages()

    assert [m["type"] for m in messages] == ["edit", "edit", "flag", "summary", "stats"]
    assert [m["data"]["id"] for m in messages[:2]] == ["old", "new"]  # oldest first
    assert messages[2]["data"] == {"edit_id": "old"}


def test_post_summary_returns_a_new_summary():
    response = TestClient(stream_client.app).post("/api/summary")
    assert response.status_code == 200
    assert set(response.json()) == {"text", "source", "at"}


def test_health_says_whether_ai_is_on():
    body = TestClient(stream_client.app).get("/health").json()
    assert body["status"] == "ok"
    assert "llm" in body
