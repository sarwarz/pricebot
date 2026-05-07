"""
Reusable scraper for AllKeyShop product pages.
Fetches a URL and extracts offer ID, merchant, edition, region, and price from the embedded JS data.
Uses session, realistic headers, retries, and rate limiting to avoid blocking.
"""
import json
import random
import re
import time
from dataclasses import dataclass
from enum import Enum
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from config import USER_AGENT, REQUEST_TIMEOUT
from logger import get_logger
from integrations.proxy_utils import get_proxies_with_label
from integrations.scraper_api import fetch_html, is_enabled as scraper_api_enabled
from utils.user_agents import get_user_agents, rotate_user_agent
from utils.validators import ValidationError, validate_url

log = get_logger(__name__)


class ScrapeError(Exception):
    """Raised when AllKeyShop scraping fails with a classifiable error."""

    class Kind(Enum):
        BLOCKED = "blocked"
        RATE_LIMITED = "rate_limited"
        TIMEOUT = "timeout"
        CONNECTION = "connection"
        SSL = "ssl"
        HTTP_ERROR = "http_error"
        PARSE_ERROR = "parse_error"
        INVALID_URL = "invalid_url"

    def __init__(self, kind: Kind, message: str, status_code: int | None = None):
        self.kind = kind
        self.status_code = status_code
        super().__init__(f"[{kind.value}] {message}")

    @property
    def is_transient(self) -> bool:
        return self.kind in (
            self.Kind.TIMEOUT,
            self.Kind.CONNECTION,
            self.Kind.RATE_LIMITED,
            self.Kind.HTTP_ERROR,
        )

_USER_AGENTS = get_user_agents(USER_AGENT)

BASE_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate, br",
    "DNT": "1",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
}

MIN_DELAY = 0.5
MAX_DELAY = 1.5
PROXY_RETRIES = 3


def _create_session() -> requests.Session:
    """Create a session with retries and realistic defaults."""
    session = requests.Session()
    retry = Retry(
        total=2,
        backoff_factor=0.3,
        status_forcelist=(429, 500, 502, 503),
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


_session: requests.Session | None = None


def _get_session() -> requests.Session:
    global _session
    if _session is None:
        _session = _create_session()
    return _session


def _get_proxies() -> tuple[dict, str] | tuple[None, str]:
    """Returns (proxies_dict, label) with actual IP + location."""
    return get_proxies_with_label()


def _build_headers(url: str) -> dict:
    parsed = urlparse(url)
    base = f"{parsed.scheme}://{parsed.netloc}"
    headers = BASE_HEADERS.copy()
    headers["User-Agent"] = rotate_user_agent(_USER_AGENTS)
    headers["Referer"] = base + "/"
    return headers


@dataclass
class Offer:
    """A single price offer from AllKeyShop."""

    offer_id: int
    merchant_id: int
    merchant_name: str
    edition: str
    region: str
    price: float
    original_price: float
    voucher_code: str | None
    voucher_discount_value: float
    voucher_discount_type: str
    price_paypal: float | None
    price_card: float | None


def _extract_game_page_trans(html: str) -> dict | None:
    """Extract the gamePageTrans JSON object from the aks-offers-js-extra script."""
    match = re.search(
        r'<script[^>]*id=["\']aks-offers-js-extra["\'][^>]*>(.*?)</script>',
        html,
        re.DOTALL | re.IGNORECASE,
    )
    if not match:
        return None

    script = match.group(1)
    start_marker = "var gamePageTrans = "
    pos = script.find(start_marker)
    if pos == -1:
        return None

    pos += len(start_marker)
    start = script.find("{", pos)
    if start == -1:
        return None

    depth = 0
    for i, c in enumerate(script[start:], start=start):
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                json_str = script[start : i + 1]
                break
    else:
        return None

    try:
        return json.loads(json_str)
    except json.JSONDecodeError:
        return None


def _resolve_edition_name(edition_id: str, editions: dict) -> str:
    if not editions:
        return edition_id
    ed = editions.get(edition_id)
    return ed.get("name", edition_id) if isinstance(ed, dict) else str(ed) if ed else edition_id


def _resolve_region_name(region_id: str, regions: dict) -> str:
    if not regions:
        return region_id
    reg = regions.get(region_id)
    if not reg:
        return region_id
    if isinstance(reg, dict):
        return reg.get("region_name") or reg.get("filter_name") or region_id
    return str(reg)


def _classify_request_error(e: requests.RequestException) -> ScrapeError:
    """Convert a requests exception into a classified ScrapeError."""
    err_str = str(e).lower()
    status = None
    if hasattr(e, "response") and e.response is not None:
        status = e.response.status_code

    if status == 403:
        return ScrapeError(ScrapeError.Kind.BLOCKED, f"HTTP 403 — possible IP block or Cloudflare", status)
    if status == 429:
        return ScrapeError(ScrapeError.Kind.RATE_LIMITED, f"HTTP 429 — rate limited, slow down", status)
    if status and status >= 500:
        return ScrapeError(ScrapeError.Kind.HTTP_ERROR, f"HTTP {status} — server error", status)
    if status and status >= 400:
        return ScrapeError(ScrapeError.Kind.HTTP_ERROR, f"HTTP {status} — client error", status)

    if any(kw in err_str for kw in ("timed out", "timeout", "read timed out")):
        return ScrapeError(ScrapeError.Kind.TIMEOUT, f"Request timed out: {e}")
    if any(kw in err_str for kw in ("ssl", "certificate", "handshake")):
        return ScrapeError(ScrapeError.Kind.SSL, f"SSL error: {e}")
    if any(kw in err_str for kw in ("connection", "refused", "reset", "dns", "name or service", "nodename", "proxy", "tunnel")):
        return ScrapeError(ScrapeError.Kind.CONNECTION, f"Connection error: {e}")

    return ScrapeError(ScrapeError.Kind.CONNECTION, f"Request error: {e}")


def scrape_allkeyshop(
    url: str,
    *,
    delay_before: bool = True,
) -> list[Offer]:
    """
    Scrape offers from an AllKeyShop product page.

    Returns list of Offer objects sorted by price ascending.
    Raises ScrapeError with a classified error kind on failure.
    """
    try:
        url = validate_url(url)
    except ValidationError as e:
        raise ScrapeError(ScrapeError.Kind.INVALID_URL, str(e)) from e

    if delay_before:
        delay = random.uniform(MIN_DELAY, MAX_DELAY)
        log.debug("Rate limit delay: %.1fs", delay)
        time.sleep(delay)

    if scraper_api_enabled():
        html = fetch_html(url)
        if html:
            data = _extract_game_page_trans(html)
            if data:
                log.info("[AllKeyShop] Decodo Scraper API fetched %s", url[:80])
                return _build_offers_from_data(data)
            log.debug("[AllKeyShop] Decodo returned HTML but no offer data, falling back to direct")

    session = _get_session()
    resp = None
    last_error: ScrapeError | None = None

    for attempt in range(1, PROXY_RETRIES + 1):
        headers = _build_headers(url)
        proxies, proxy_label = _get_proxies()
        if proxies:
            log.info("[AllKeyShop] GET %s via proxy (%s) [attempt %d/%d]", url[:80], proxy_label, attempt, PROXY_RETRIES)
        else:
            log.debug("GET %s [attempt %d/%d]", url, attempt, PROXY_RETRIES)

        try:
            resp = session.get(url, headers=headers, proxies=proxies, timeout=REQUEST_TIMEOUT)
            resp.raise_for_status()
            last_error = None
            break
        except requests.RequestException as e:
            classified = _classify_request_error(e)
            last_error = classified

            is_retryable = classified.kind in (
                ScrapeError.Kind.TIMEOUT,
                ScrapeError.Kind.CONNECTION,
                ScrapeError.Kind.HTTP_ERROR,
            )
            if is_retryable and attempt < PROXY_RETRIES:
                wait = 2 * attempt
                log.warning(
                    "[AllKeyShop] %s (attempt %d/%d), retrying in %ds",
                    classified, attempt, PROXY_RETRIES, wait,
                )
                time.sleep(wait)
                session = _create_session()
                continue

            if classified.kind == ScrapeError.Kind.RATE_LIMITED:
                wait = 10 * attempt
                if attempt < PROXY_RETRIES:
                    log.warning("[AllKeyShop] Rate limited! Waiting %ds before retry (attempt %d/%d)", wait, attempt, PROXY_RETRIES)
                    time.sleep(wait)
                    session = _create_session()
                    continue
                log.error("[AllKeyShop] Rate limited after %d attempts for %s", PROXY_RETRIES, url[:80])
            elif classified.kind == ScrapeError.Kind.BLOCKED:
                log.error("[AllKeyShop] Blocked (403) for %s — IP may be banned", url[:80])
            else:
                log.error("[AllKeyShop] %s for %s", classified, url[:80])
            raise classified from e

    if last_error is not None:
        raise last_error

    if resp is None:
        raise ScrapeError(ScrapeError.Kind.CONNECTION, "No response received after all attempts")

    if resp.status_code == 403:
        raise ScrapeError(ScrapeError.Kind.BLOCKED, "HTTP 403 — blocked by AllKeyShop", 403)

    content_length = len(resp.text or "")
    if content_length < 500:
        log.warning("[AllKeyShop] Suspiciously short response (%d chars) — may be blocked or empty page", content_length)

    data = _extract_game_page_trans(resp.text)
    if not data:
        if "just a moment" in resp.text.lower():
            raise ScrapeError(ScrapeError.Kind.BLOCKED, "Cloudflare challenge page detected")
        if content_length < 500:
            raise ScrapeError(ScrapeError.Kind.PARSE_ERROR, f"No offer data found (response only {content_length} chars — likely blocked)")
        log.warning("[AllKeyShop] No gamePageTrans data found in response (%d chars)", content_length)
        return []

    return _build_offers_from_data(data)


def _build_offers_from_data(data: dict) -> list[Offer]:
    """Build Offer list from parsed gamePageTrans data."""
    log.debug("Parsed %d offer(s)", len(data.get("prices", [])))
    prices = data.get("prices", [])
    editions = data.get("editions", {})
    regions = data.get("regions", {})
    offers = []
    for p in prices:
        try:
            offer_id = int(p.get("id") or 0)
            merchant_id = int(p.get("merchant") or 0)
            merchant_name = p.get("merchantName", "")
            edition_id = str(p.get("edition", ""))
            region_id = str(p.get("region", ""))
            edition = _resolve_edition_name(edition_id, editions)
            region = _resolve_region_name(region_id, regions)
            price = float(p.get("price") or 0)
            original = float(p.get("originalPrice") or 0)
            voucher = p.get("voucher_code")
            voucher_discount_value = float(p.get("voucher_discount_value") or 0)
            voucher_discount_type = str(p.get("voucher_discount_type") or "")
            price_paypal = p.get("pricePaypal")
            price_card = p.get("priceCard")
            if price_paypal is not None:
                price_paypal = float(price_paypal)
            if price_card is not None:
                price_card = float(price_card)

            offers.append(
                Offer(
                    offer_id=offer_id,
                    merchant_id=merchant_id,
                    merchant_name=merchant_name,
                    edition=edition,
                    region=region,
                    price=price,
                    original_price=original,
                    voucher_code=voucher,
                    voucher_discount_value=voucher_discount_value,
                    voucher_discount_type=voucher_discount_type,
                    price_paypal=price_paypal,
                    price_card=price_card,
                )
            )
        except (ValueError, TypeError, KeyError) as e:
            log.debug("[AllKeyShop] Skipping malformed offer entry: %s", e)
            continue
    offers.sort(key=lambda o: o.price)
    return offers


if __name__ == "__main__":
    import sys

    url = sys.argv[1] if len(sys.argv) > 1 else "https://www.allkeyshop.com/catalogue/example"
    log.info("Scraping: %s", url)
    try:
        offers = scrape_allkeyshop(url)
        for i, o in enumerate(offers[:15], 1):
            log.info(
                "%d. [offer_id=%d] %s | %s | %s | $%.2f",
                i, o.offer_id, o.merchant_name, o.edition, o.region, o.price,
            )
        if len(offers) > 15:
            log.info("... and %d more", len(offers) - 15)
    except Exception as e:
        log.exception("Error: %s", e)
