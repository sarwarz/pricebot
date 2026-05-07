"""
CTX Feed API client — list feeds & trigger generation via WordPress REST API.

Endpoints:
    GET  /wp-json/ctxfeed/v1/manage_feeds          List all feeds
    POST /wp-json/ctxfeed/v1/make_feed/generate     Generate a feed

Auth: WordPress Application Passwords (Basic Auth)

Usage as module:
    from ctxfeed_api import list_feeds, generate_feed
    feeds = list_feeds()
    result = generate_feed("wf_feed_google_shopping")

Usage as CLI:
    python ctxfeed_api.py list
    python ctxfeed_api.py generate <feed_name>
"""
import sys

import requests

from config import WC_URL, WP_APP_USER, WP_APP_PASSWORD, REQUEST_TIMEOUT
from logger import get_logger

log = get_logger(__name__)

_BASE = f"{WC_URL}/wp-json/ctxfeed/v1"


def _auth() -> tuple[str, str]:
    if not WP_APP_USER or not WP_APP_PASSWORD:
        raise RuntimeError(
            "WP_APP_USER and WP_APP_PASSWORD must be set in .env "
            "(WordPress Admin → Users → Application Passwords)"
        )
    return (WP_APP_USER, WP_APP_PASSWORD)


def list_feeds() -> list[dict] | None:
    """
    GET /wp-json/ctxfeed/v1/manage_feeds
    Returns list of feed dicts with option_name, filename, provider, feedType, status.
    Returns None on error.
    """
    url = f"{_BASE}/manage_feeds"
    try:
        resp = requests.get(url, auth=_auth(), timeout=REQUEST_TIMEOUT)
        if resp.status_code == 200:
            data = resp.json()
            raw = data.get("data", [])
            feeds = []
            for f in raw:
                info = f.get("option_value", {})
                rules = info.get("feedrules", {})
                status = info.get("status", 1)
                feeds.append({
                    "option_name": f.get("option_name", ""),
                    "filename": rules.get("filename", ""),
                    "provider": rules.get("provider", ""),
                    "feed_type": rules.get("feedType", ""),
                    "status": "active" if str(status) == "1" else "inactive",
                })
            log.info("[CTX Feed] Found %d feed(s)", len(feeds))
            return feeds
        log.error("[CTX Feed] List feeds failed (HTTP %d): %s", resp.status_code, resp.text[:200])
        return None
    except Exception as e:
        log.error("[CTX Feed] List feeds error: %s", e)
        return None


def generate_feed(feed_name: str) -> dict | None:
    """
    Trigger full feed generation for the given feed option name.
    Returns response dict on success, None on error.
    """
    try:
        resp = requests.post(
            f"{_BASE}/make_feed/generate",
            json={"feed_name": feed_name},
            auth=_auth(),
            timeout=max(REQUEST_TIMEOUT, 120),
        )
        data = resp.json()

        if resp.status_code == 200 and (data.get("success") or data.get("status") == 200):
            result = data.get("data", {})
            log.info(
                "[CTX Feed] Generated: %s → %s",
                feed_name, result.get("feed_url", ""),
            )
            return result

        msg = data.get("message") or data.get("data", {}).get("message", resp.text[:200])
        log.error("[CTX Feed] Generate failed for %s (HTTP %d): %s", feed_name, resp.status_code, msg)
        return None
    except Exception as e:
        log.error("[CTX Feed] Generate error for %s: %s", feed_name, e)
        return None


if __name__ == "__main__":
    cmds = ("list", "generate")
    if len(sys.argv) < 2 or sys.argv[1] not in cmds:
        print("Usage:")
        print("  python ctxfeed_api.py list")
        print("  python ctxfeed_api.py generate <feed_name>")
        sys.exit(1)

    cmd = sys.argv[1]

    if cmd == "list":
        feeds = list_feeds()
        if feeds:
            for f in feeds:
                log.info(
                    "  [%s] %s — %s.%s (%s)",
                    f["status"].upper(), f["option_name"],
                    f["filename"], f["feed_type"], f["provider"],
                )
        else:
            log.warning("No feeds found or API error")

    elif cmd == "generate":
        if len(sys.argv) < 3:
            print("Usage: python ctxfeed_api.py generate <feed_name>")
            sys.exit(1)
        result = generate_feed(sys.argv[2])
        if result:
            log.info("Success: %s", result.get("message", ""))
            log.info("Feed URL: %s", result.get("feed_url", ""))
        else:
            log.error("Failed to generate feed")
            sys.exit(1)
