"""
Crawl delay tracker — measures how long AllKeyShop takes to pick up price changes.

After a WooCommerce price update, saves the expected price + timestamp.
On each AllKeyShop scrape, checks if the price has been picked up.
Logs the crawl delay when confirmed.

Enable/disable via CRAWL_TRACKER_ENABLED in .env.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

from config import CRAWL_TRACKER_ENABLED
from logger import get_logger

log = get_logger(__name__)

_TRACKER_FILE = Path(__file__).parent.parent / "data" / "crawl_tracker.json"


def _load() -> dict:
    if _TRACKER_FILE.exists():
        try:
            return json.loads(_TRACKER_FILE.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}
    return {}


def _save(data: dict) -> None:
    _TRACKER_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def record_update(offer_id: int, expected_price: float) -> None:
    """Call after WooCommerce price is updated. Saves pending price to track."""
    if not CRAWL_TRACKER_ENABLED:
        return
    data = _load()
    key = str(offer_id)
    now = datetime.now(timezone.utc).isoformat()
    data[key] = {
        "expected_price": expected_price,
        "updated_at": now,
        "confirmed": False,
    }
    _save(data)
    log.info("[Crawl Tracker] Pending: offer #%d updated to $%.2f at %s", offer_id, expected_price, now[:19])


def check_crawl(offer_id: int, allkeyshop_price: float) -> None:
    """Call after AllKeyShop scrape. Checks if pending price has been picked up."""
    if not CRAWL_TRACKER_ENABLED:
        return
    data = _load()
    key = str(offer_id)

    if key not in data or data[key].get("confirmed"):
        return

    entry = data[key]
    expected = entry["expected_price"]
    updated_at = entry["updated_at"]

    try:
        updated_dt = datetime.fromisoformat(updated_at)
    except (ValueError, TypeError):
        return

    now = datetime.now(timezone.utc)
    elapsed = now - updated_dt
    elapsed_str = _format_duration(elapsed.total_seconds())

    if abs(allkeyshop_price - expected) < 0.005:
        data[key]["confirmed"] = True
        data[key]["confirmed_at"] = now.isoformat()
        data[key]["delay_seconds"] = int(elapsed.total_seconds())
        _save(data)
        log.info(
            "[Crawl Tracker] CONFIRMED: offer #%d now $%.2f on AllKeyShop — delay: %s",
            offer_id, allkeyshop_price, elapsed_str,
        )
    else:
        log.info(
            "[Crawl Tracker] Waiting: offer #%d shows $%.2f on AllKeyShop (expected $%.2f, %s elapsed)",
            offer_id, allkeyshop_price, expected, elapsed_str,
        )


def get_avg_delay() -> float | None:
    """Get average confirmed crawl delay in seconds. Returns None if no data."""
    if not CRAWL_TRACKER_ENABLED:
        return None
    data = _load()
    delays = [e["delay_seconds"] for e in data.values() if e.get("confirmed") and "delay_seconds" in e]
    if not delays:
        return None
    return sum(delays) / len(delays)


def _format_duration(seconds: float) -> str:
    s = int(seconds)
    if s < 60:
        return f"{s}s"
    m, sec = divmod(s, 60)
    if m < 60:
        return f"{m}m {sec}s"
    h, m = divmod(m, 60)
    return f"{h}h {m}m {sec}s"
