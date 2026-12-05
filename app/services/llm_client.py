"""Creates the Claude (Anthropic) client, or returns None when no API key is set,
so every AI feature can fall back to its non-LLM version.

ANTHROPIC_API_KEY is optional; without it the AI features use rules and templates.
The model is set in config.py (WIKIPULSE_MODEL).
"""

import logging
import os

logger = logging.getLogger("wikipulse.llm")

TIMEOUT_SECONDS = 15.0

_client = None


def has_api_key() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def get_llm_client():
    """The shared async client, or None when there is no key (or the SDK is missing)."""
    global _client
    if not has_api_key():
        return None
    if _client is None:
        try:
            import anthropic

            _client = anthropic.AsyncAnthropic(timeout=TIMEOUT_SECONDS)
        except Exception:
            logger.exception("Could not create the LLM client")
            return None
    return _client
