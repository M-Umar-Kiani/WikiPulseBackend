"""All settings in one place. The first four can be set with environment variables:

    WIKIPULSE_SOURCE        replay (default) or live
    WIKIPULSE_REPLAY_FILE   file to replay (default: sample_events.jsonl in the backend folder)
    WIKIPULSE_REPLAY_SPEED  1 = real time (default), 10 = ten times faster
    WIKIPULSE_MODEL         Claude model for the AI features (default claude-haiku-5-5)
    ANTHROPIC_API_KEY       optional: turns on the AI (read in services/llm_client.py)
"""

import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent

SOURCE = os.environ.get("WIKIPULSE_SOURCE", "replay").strip().lower()
REPLAY_FILE = Path(os.environ.get("WIKIPULSE_REPLAY_FILE", BACKEND_DIR / "sample_events.jsonl"))
REPLAY_SPEED = float(os.environ.get("WIKIPULSE_REPLAY_SPEED", "1"))
# Small and cheap: the assessment key has a spending limit.
MODEL = os.environ.get("WIKIPULSE_MODEL", "claude-haiku-5-5")

STATS_INTERVAL_SECONDS = 1.0
SUMMARY_INTERVAL_SECONDS = 30.0
SUMMARY_FIRST_DELAY_SECONDS = 5.0  # let some edits arrive before the first summary
MAX_AI_IN_FLIGHT = 5  # LLM vandalism reviews running at the same time
RECENT_SIZE = 50  # edits and flags kept for browsers that join late

# Messages waiting for one browser. When full, the oldest is dropped so a slow
# browser never slows down the stream reader or the other browsers.
CLIENT_QUEUE_SIZE = 1000
ALLOWED_ORIGINS = ["http://localhost:5173"]
