"""Starts the WikiPulse server: creates the FastAPI app, adds CORS and the routes,
and runs the background tasks (the edit source, stats every 1 s, summary every 30 s).

This file started as the starter's stream_client.py; the pieces now live in:
    config.py             settings
    api/routes.py         GET /health, POST /api/summary, WebSocket /ws
    core/                 models, parsing (clean + de-dup), rolling stats
    sources/wikimedia.py  live SSE stream and sample-file replay
    services/             pipeline, broadcaster (Hub), vandalism, summary, LLM client

Run (from the WikiPulseBackend folder):
    pip install -r requirements.txt
    uvicorn app.main:app --reload
"""

import asyncio
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router
from app.config import ALLOWED_ORIGINS, SOURCE
from app.services.llm_client import has_api_key
from app.services.pipeline import pipeline

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("wikipulse")


@asynccontextmanager
async def lifespan(app: FastAPI):
    source = pipeline.source()  # a bad WIKIPULSE_SOURCE stops the server here
    logger.info("Source: %s, AI: %s", SOURCE, "on" if has_api_key() else "off (no ANTHROPIC_API_KEY)")
    # Keep references so the tasks are not garbage-collected.
    app.state.tasks = [
        asyncio.create_task(source),
        asyncio.create_task(pipeline.send_stats_forever()),
        asyncio.create_task(pipeline.send_summary_forever()),
    ]
    yield
    tasks = [*app.state.tasks, *pipeline.ai_tasks]
    for task in tasks:
        task.cancel()
    for task in tasks:
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(title="WikiPulse", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(router)
