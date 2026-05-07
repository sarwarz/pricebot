"""
Competitor price history, change detection, and stability tracking for watchdog mode.

Each entry tracks:
  - Current competitor price + metadata
  - stable_since: timestamp when price last changed (or first seen)
  - stable_checks: consecutive checks without a price change
  - last_check_at: when this entry was last checked (for watchdog interval)
"""
import json
from datetime import datetime, timezone
from pathlib import Path

from logger import get_logger

log = get_logger(__name__)


def _default_path() -> Path:
    return Path(__file__).parent.parent / "data" / "price_history.json"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def load(path: Path | None = None) -> dict[str, dict]:
    """Load price history. Returns {key: entry_dict}."""
    p = path or _default_path()
    if not p.exists():
        return {}
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return {}
        for key, entry in data.items():
            if "stable_since" not in entry:
                entry["stable_since"] = entry.get("timestamp", _now_iso())
                entry["stable_checks"] = 0
                entry["last_check_at"] = entry.get("timestamp", _now_iso())
        return data
    except (json.JSONDecodeError, OSError) as e:
        log.warning("Could not load price history: %s", e)
        return {}


def save(history: dict[str, dict], path: Path | None = None) -> None:
    """Save price history."""
    p = path or _default_path()
    try:
        with open(p, "w", encoding="utf-8") as f:
            json.dump(history, f, indent=2)
    except OSError as e:
        log.warning("Could not save price history: %s", e)


def detect_change(
    key: str,
    competitor_price: float,
    competitor_merchant_id: int,
    competitor_merchant_name: str,
    our_price: float,
    history: dict[str, dict],
) -> tuple[bool, float | None]:
    """
    Check if competitor price changed.
    Returns (changed: bool, old_price: float | None).
    """
    prev = history.get(key)
    if not prev:
        return (False, None)
    old = prev.get("competitor_price")
    if old is None:
        return (False, None)
    try:
        old_f = float(old)
    except (TypeError, ValueError):
        return (False, None)
    if abs(old_f - competitor_price) < 0.001:
        return (False, old_f)
    return (True, old_f)


def update_history(
    key: str,
    competitor_price: float,
    competitor_merchant_id: int,
    competitor_merchant_name: str,
    our_price: float,
    history: dict[str, dict],
) -> None:
    """Update history entry. Tracks stability counters for watchdog mode."""
    now = _now_iso()
    prev = history.get(key)

    if prev:
        old_price = prev.get("competitor_price")
        try:
            old_f = float(old_price) if old_price is not None else None
        except (TypeError, ValueError):
            old_f = None

        if old_f is not None and abs(old_f - competitor_price) < 0.001:
            stable_since = prev.get("stable_since", now)
            stable_checks = prev.get("stable_checks", 0) + 1
        else:
            stable_since = now
            stable_checks = 0
    else:
        stable_since = now
        stable_checks = 0

    history[key] = {
        "competitor_price": competitor_price,
        "competitor_merchant_id": competitor_merchant_id,
        "competitor_merchant_name": competitor_merchant_name,
        "our_price": our_price,
        "timestamp": now,
        "stable_since": stable_since,
        "stable_checks": stable_checks,
        "last_check_at": now,
    }


def get_stable_hours(key: str, history: dict[str, dict]) -> float:
    """Return hours since the competitor price last changed for this key."""
    entry = history.get(key)
    if not entry:
        return 0.0
    stable_since = entry.get("stable_since")
    if not stable_since:
        return 0.0
    try:
        dt = datetime.fromisoformat(stable_since)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = datetime.now(timezone.utc) - dt
        return delta.total_seconds() / 3600
    except (ValueError, TypeError):
        return 0.0


def should_switch_to_watchdog(key: str, history: dict[str, dict], threshold_hours: float) -> bool:
    """Return True if the product's competitor price has been stable long enough for watchdog."""
    return get_stable_hours(key, history) >= threshold_hours


def is_watchdog_check_due(key: str, history: dict[str, dict], watchdog_interval: int) -> bool:
    """Return True if enough time has passed since last watchdog check."""
    entry = history.get(key)
    if not entry:
        return True
    last_check = entry.get("last_check_at")
    if not last_check:
        return True
    try:
        dt = datetime.fromisoformat(last_check)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        elapsed = (datetime.now(timezone.utc) - dt).total_seconds()
        return elapsed >= watchdog_interval
    except (ValueError, TypeError):
        return True
