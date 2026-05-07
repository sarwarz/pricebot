"""
Telegram Bot API notifier — sends error alerts only.
Includes throttling to prevent spam on repeated failures.
"""
import time
from threading import Lock

import requests

from config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, TELEGRAM_COOLDOWN, TELEGRAM_ENABLED
from logger import get_logger

log = get_logger(__name__)

_API_URL = "https://api.telegram.org/bot{token}/sendMessage"
_SEND_TIMEOUT = 10

_last_sent: dict[str, float] = {}
_lock = Lock()


def _is_configured() -> bool:
    return TELEGRAM_ENABLED and bool(TELEGRAM_BOT_TOKEN) and bool(TELEGRAM_CHAT_ID)


def alert_error(row_idx: int, error_type: str, detail: str) -> bool:
    """
    Send an error alert to Telegram.

    Duplicate alerts (same row + error type) are suppressed for
    TELEGRAM_COOLDOWN seconds to prevent spam.

    Args:
        row_idx: CSV row number (0 for bot-level errors).
        error_type: Short error classification (BLOCKED, TIMEOUT, etc.).
        detail: Human-readable error detail.
    """
    if not _is_configured():
        return False

    throttle_key = f"error:{row_idx}:{error_type}"
    with _lock:
        now = time.time()
        if now - _last_sent.get(throttle_key, 0) < TELEGRAM_COOLDOWN:
            return False
        _last_sent[throttle_key] = now

    row_line = f"Row: {row_idx}\n" if row_idx else ""
    msg = (
        f"<b>Error</b>\n"
        f"{row_line}"
        f"Type: <code>{error_type}</code>\n"
        f"{detail}"
    )

    url = _API_URL.format(token=TELEGRAM_BOT_TOKEN)
    try:
        resp = requests.post(
            url,
            json={
                "chat_id": TELEGRAM_CHAT_ID,
                "text": msg,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=_SEND_TIMEOUT,
        )
        if resp.status_code == 200:
            log.debug("[Telegram] Error alert sent: %s", error_type)
            return True
        log.warning("[Telegram] API returned %d: %s", resp.status_code, resp.text[:200])
        return False
    except requests.RequestException as e:
        log.warning("[Telegram] Failed to send alert: %s", e)
        return False
