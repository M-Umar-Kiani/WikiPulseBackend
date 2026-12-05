"""All endpoints: GET /health, POST /api/summary and WebSocket /ws."""

from fastapi import APIRouter, WebSocket

from app.config import SOURCE
from app.services.llm_client import has_api_key
from app.services.pipeline import hub, pipeline

router = APIRouter()


@router.get("/health")
async def health():
    return {
        "status": "ok",
        "source": SOURCE,
        "clients": len(hub.clients),
        "seen": pipeline.stats.total_seen,
        "flags": len(pipeline.recent_flags),
        "llm": has_api_key(),
    }


@router.post("/api/summary")
async def summary_now():
    """Make a new Pulse summary now (the dashboard's Refresh button)."""
    return await pipeline.refresh_summary()


@router.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    # A new browser first gets the last 50 edits, the last 50 flags, the summary and the stats.
    await hub.serve(ws, pipeline.hello_messages())
