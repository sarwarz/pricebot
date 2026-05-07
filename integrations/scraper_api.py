"""
Decodo Scraper API client — fetches HTML via their service.
Used for AllKeyShop and competitor scraping when direct requests are blocked.
"""
import base64
import requests

from config import SCRAPER_API_AUTH, SCRAPER_API_ENABLED, SCRAPER_API_TIMEOUT, SCRAPER_API_URL
from logger import get_logger

log = get_logger(__name__)


def _get_auth_header() -> str | None:
    """
    Build Authorization header.
    Accepts: 'Basic <base64>' or 'username:password' (plain — we Base64-encode).
    """
    raw = (SCRAPER_API_AUTH or "").strip()
    if not raw:
        return None
    if raw.lower().startswith("basic "):
        rest = raw[6:].strip()
        if ":" in rest:
            rest = base64.b64encode(rest.encode()).decode()
        return f"Basic {rest}"
    if ":" in raw:
        return f"Basic {base64.b64encode(raw.encode()).decode()}"
    return f"Basic {raw}"


def fetch_html(url: str, timeout: int | None = None) -> str | None:
    """
    Fetch page HTML via Decodo Scraper API.

    Returns HTML string or None on failure. Supports Decodo response format:
    {"results": [{"content": "<html>..."}]} and common alternatives.
    """
    if not SCRAPER_API_ENABLED or not SCRAPER_API_AUTH or not SCRAPER_API_URL:
        return None

    auth = _get_auth_header()
    if not auth:
        return None

    tout = timeout if timeout is not None else SCRAPER_API_TIMEOUT
    try:
        resp = requests.post(
            SCRAPER_API_URL,
            json={"url": url, "headless": "html"},
            headers={
                "accept": "application/json",
                "content-type": "application/json",
                "authorization": auth,
            },
            timeout=tout,
        )
        if resp.status_code != 200:
            log.debug("[ScraperAPI] Decodo returned %d for %s", resp.status_code, url[:60])
            return None

        data = resp.json()
        if not isinstance(data, dict):
            return None

        results = data.get("results")
        if isinstance(results, list) and results:
            first = results[0]
            if isinstance(first, dict):
                content = first.get("content")
                if content and isinstance(content, str) and len(content) > 100:
                    log.debug("[ScraperAPI] Decodo returned %d chars for %s", len(content), url[:60])
                    return content

        for key in ("html", "content", "data", "body"):
            val = data.get(key)
            if val and isinstance(val, str) and len(val) > 100:
                log.debug("[ScraperAPI] Decodo returned %d chars for %s", len(val), url[:60])
                return val
            if isinstance(val, dict) and "html" in val:
                h = val.get("html")
                if h and isinstance(h, str):
                    return h

        log.debug("[ScraperAPI] No HTML in Decodo response keys: %s", list(data.keys())[:10])
        return None

    except requests.RequestException as e:
        log.debug("[ScraperAPI] Request failed for %s: %s", url[:60], e)
        return None
    except (ValueError, TypeError) as e:
        log.debug("[ScraperAPI] Parse error for %s: %s", url[:60], e)
        return None


def is_enabled() -> bool:
    """Return True if Decodo Scraper API is configured and enabled."""
    return bool(SCRAPER_API_ENABLED and SCRAPER_API_AUTH and SCRAPER_API_URL)
