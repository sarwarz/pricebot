"""
Real-time price scraper for competitor product pages (WooCommerce + Shopify).
Strategy: CloudScraper (CF bypass) → HTML scraping → WooCommerce Store API → Shopify JSON API.
"""
import re
import random
import time
from urllib.parse import urlparse

import cloudscraper
import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from config import REQUEST_TIMEOUT, USER_AGENT
from logger import get_logger
from integrations.proxy_utils import get_proxies_with_label
from integrations.scraper_api import fetch_html, is_enabled as scraper_api_enabled
from utils.user_agents import get_user_agents, rotate_user_agent

log = get_logger(__name__)

_USER_AGENTS = get_user_agents(USER_AGENT)

# WooCommerce price selectors
_WC_SELECTORS = [
    "p.price ins .woocommerce-Price-amount bdi",
    "p.price .woocommerce-Price-amount bdi",
    "span.woocommerce-Price-amount bdi",
    ".summary p.price bdi",
    ".product p.price bdi",
    "p.price ins",
    "p.price",
]

# Shopify price selectors
_SHOPIFY_SELECTORS = [
    ".product__price .money",
    ".product-single__price",
    ".price__regular .price-item--regular",
    ".price__sale .price-item--sale",
    "[data-product-price]",
    "span.money",
    ".product-price",
]

PROXY_RETRIES = 2



def _create_session() -> requests.Session:
    session = requests.Session()
    retry = Retry(total=2, backoff_factor=0.5, status_forcelist=(429, 500, 502, 503))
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


def _build_headers(url: str) -> dict:
    parsed = urlparse(url)
    return {
        "User-Agent": rotate_user_agent(_USER_AGENTS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": f"{parsed.scheme}://{parsed.netloc}/",
        "DNT": "1",
        "Connection": "keep-alive",
    }


def _get_proxies() -> tuple[dict, str] | tuple[None, str]:
    """Returns (proxies_dict, label) with actual IP + location."""
    return get_proxies_with_label()


def _parse_price(text: str) -> float | None:
    """Extract numeric price from text like '$18.99', '18,99 €', '€ 18.99'."""
    if not text:
        return None
    cleaned = text.strip()
    cleaned = re.sub(r"[^\d.,]", "", cleaned)
    if not cleaned:
        return None
    if "," in cleaned and "." in cleaned:
        if cleaned.index(",") < cleaned.index("."):
            cleaned = cleaned.replace(",", "")
        else:
            cleaned = cleaned.replace(".", "").replace(",", ".")
    elif "," in cleaned:
        parts = cleaned.split(",")
        if len(parts) == 2 and len(parts[1]) == 2:
            cleaned = cleaned.replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    try:
        return round(float(cleaned), 2)
    except ValueError:
        return None


def _extract_slug(url: str) -> str | None:
    """Extract product slug from URL like /product/my-product/ or /products/my-product."""
    path = urlparse(url).path.rstrip("/")
    parts = path.split("/")
    if len(parts) >= 2:
        return parts[-1]
    return None


def _is_proxy_error(e: Exception) -> bool:
    err_str = str(e).lower()
    return any(kw in err_str for kw in ("proxy", "tunnel", "503 service unavailable", "timed out"))


def _fetch_html(url: str) -> BeautifulSoup | None:
    """Fetch page HTML: Decodo API (if enabled) → proxy retry → CloudScraper fallback."""
    domain = urlparse(url).netloc

    if scraper_api_enabled():
        html = fetch_html(url)
        if html:
            soup = BeautifulSoup(html, "html.parser")
            title = soup.find("title")
            if title and "just a moment" in (title.get_text() or "").lower():
                log.debug("[Competitor] Decodo returned Cloudflare challenge for %s, falling back", domain)
            else:
                log.info("[Competitor] Decodo Scraper API fetched %s", url[:80])
                return soup

    cf_blocked = False
    last_proxies = None

    for attempt in range(1, PROXY_RETRIES + 1):
        session = _get_session()
        headers = _build_headers(url)
        proxies, proxy_label = _get_proxies()
        last_proxies = proxies
        if proxies:
            log.info("[Competitor] GET %s via proxy (%s) [attempt %d/%d]", url[:80], proxy_label, attempt, PROXY_RETRIES)

        try:
            resp = session.get(url, headers=headers, proxies=proxies, timeout=REQUEST_TIMEOUT)
            if resp.status_code == 403:
                cf_blocked = True
                break
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "html.parser")
            title = soup.find("title")
            if title and "just a moment" in (title.get_text() or "").lower():
                cf_blocked = True
                break
            return soup
        except requests.RequestException as e:
            if _is_proxy_error(e) and attempt < PROXY_RETRIES:
                log.warning("[Competitor] Proxy error for %s (attempt %d/%d), retrying: %s", domain, attempt, PROXY_RETRIES, e)
                time.sleep(2)
                continue
            log.warning("[Competitor] HTML fetch failed for %s: %s", domain, e)
            cf_blocked = True
            break

    if cf_blocked:
        return _fetch_html_cloudscraper(url, last_proxies, proxy_label if last_proxies else "direct")

    return None


def _fetch_html_cloudscraper(url: str, proxies: dict | None, proxy_label: str) -> BeautifulSoup | None:
    """Retry with cloudscraper to bypass Cloudflare protection."""
    domain = urlparse(url).netloc
    log.info("[Competitor] Cloudflare detected on %s — retrying with CloudScraper", domain)
    try:
        scraper = cloudscraper.create_scraper(
            browser={"browser": "chrome", "platform": "windows", "mobile": False},
        )
        resp = scraper.get(url, proxies=proxies, timeout=REQUEST_TIMEOUT + 10)
        if resp.status_code != 200:
            log.warning("[Competitor] CloudScraper got HTTP %d for %s", resp.status_code, domain)
            return None
    except Exception as e:
        log.warning("[Competitor] CloudScraper failed for %s: %s", domain, e)
        return None

    soup = BeautifulSoup(resp.text, "html.parser")

    title = soup.find("title")
    if title and "just a moment" in (title.get_text() or "").lower():
        log.warning("[Competitor] CloudScraper could not bypass Cloudflare on %s", domain)
        return None

    log.info("[Competitor] CloudScraper bypassed Cloudflare on %s", domain)
    return soup


def _price_from_selectors(soup: BeautifulSoup, selectors: list[str], domain: str, label: str) -> float | None:
    """Try CSS selectors and return first valid price found."""
    for selector in selectors:
        el = soup.select_one(selector)
        if el:
            price = _parse_price(el.get_text())
            if price and price > 0:
                log.info("[Competitor] %s → $%.2f (HTML %s: %s)", domain, price, label, selector.split()[0])
                return price
    return None


def _shopify_currency_is_eur(soup: BeautifulSoup) -> bool:
    """Check Shopify currency meta tag. Returns True if EUR or no tag found."""
    for prop in ("og:price:currency", "product:price:currency"):
        tag = soup.find("meta", {"property": prop})
        if tag and tag.get("content"):
            return tag["content"].strip().upper() == "EUR"
    return True


def _price_from_meta(soup: BeautifulSoup, domain: str) -> float | None:
    """Try meta tags. Currency check applies only to Shopify (og:price:amount)."""
    # WooCommerce: product:price:amount (no currency check needed, always EUR)
    wc_tag = soup.find("meta", {"property": "product:price:amount"})
    if wc_tag and wc_tag.get("content"):
        price = _parse_price(wc_tag["content"])
        if price and price > 0:
            log.info("[Competitor] %s → €%.2f (HTML meta: product:price:amount)", domain, price)
            return price

    # Shopify: og:price:amount (currency check required)
    shopify_tag = soup.find("meta", {"property": "og:price:amount"})
    if shopify_tag and shopify_tag.get("content"):
        if not _shopify_currency_is_eur(soup):
            currency_tag = soup.find("meta", {"property": "og:price:currency"}) or soup.find("meta", {"property": "product:price:currency"})
            curr = currency_tag["content"].strip() if currency_tag else "unknown"
            log.warning("[Competitor] %s Shopify currency is %s (not EUR), skipping", domain, curr)
            return None
        price = _parse_price(shopify_tag["content"])
        if price and price > 0:
            log.info("[Competitor] %s → €%.2f (HTML meta: og:price:amount)", domain, price)
            return price

    return None


def _scrape_via_html(url: str) -> float | None:
    """Attempt 1: scrape price from HTML (WooCommerce + Shopify selectors + meta tags)."""
    soup = _fetch_html(url)
    if soup is None:
        return None

    domain = urlparse(url).netloc

    # Try WooCommerce selectors
    price = _price_from_selectors(soup, _WC_SELECTORS, domain, "WC")
    if price:
        return price

    # Try Shopify selectors
    price = _price_from_selectors(soup, _SHOPIFY_SELECTORS, domain, "Shopify")
    if price:
        return price

    # Try meta tags (works for both WooCommerce and Shopify)
    price = _price_from_meta(soup, domain)
    if price:
        return price

    return None


def _api_request(api_url: str, label: str, domain: str) -> requests.Response | None:
    """Make an API request with proxy retry logic."""
    for attempt in range(1, PROXY_RETRIES + 1):
        session = _get_session()
        headers = {"User-Agent": rotate_user_agent(_USER_AGENTS), "Accept": "application/json"}
        proxies, proxy_label = _get_proxies()
        if proxies:
            log.info("[Competitor] %s %s via proxy (%s) [attempt %d/%d]", label, domain, proxy_label, attempt, PROXY_RETRIES)
        try:
            resp = session.get(api_url, headers=headers, proxies=proxies, timeout=REQUEST_TIMEOUT)
            return resp
        except requests.RequestException as e:
            if _is_proxy_error(e) and attempt < PROXY_RETRIES:
                log.warning("[Competitor] Proxy error for %s %s (attempt %d/%d), retrying: %s", label, domain, attempt, PROXY_RETRIES, e)
                time.sleep(2)
                continue
            log.debug("[Competitor] %s failed for %s: %s", label, domain, e)
            return None
    return None


def _scrape_via_wc_api(url: str) -> float | None:
    """Attempt 2: WooCommerce Store API (/wp-json/wc/store/v1/products?slug=...)."""
    parsed = urlparse(url)
    slug = _extract_slug(url)
    if not slug:
        return None

    base = f"{parsed.scheme}://{parsed.netloc}"
    api_url = f"{base}/wp-json/wc/store/v1/products?slug={slug}"

    resp = _api_request(api_url, "WC API", parsed.netloc)
    if resp is None:
        return None

    try:
        if resp.status_code != 200:
            log.debug("[Competitor] WC Store API returned %d for %s", resp.status_code, parsed.netloc)
            return None
        data = resp.json()
    except (requests.RequestException, ValueError) as e:
        log.debug("[Competitor] WC Store API failed for %s: %s", parsed.netloc, e)
        return None

    if not data:
        return None

    product = data[0] if isinstance(data, list) else data
    prices = product.get("prices", {})
    raw_price = prices.get("price") or prices.get("regular_price") or ""
    if not raw_price:
        return None

    try:
        minor_units = int(prices.get("currency_minor_unit", 2))
        price = round(int(raw_price) / (10 ** minor_units), 2)
    except (ValueError, TypeError):
        price = _parse_price(str(raw_price))

    if price and price > 0:
        log.info("[Competitor] %s → $%.2f (WC Store API)", parsed.netloc, price)
        return price
    return None


def _scrape_via_shopify_api(url: str) -> float | None:
    """Attempt 3: Shopify Product JSON API (/products/<slug>.json)."""
    parsed = urlparse(url)
    slug = _extract_slug(url)
    if not slug:
        return None

    base = f"{parsed.scheme}://{parsed.netloc}"
    api_url = f"{base}/products/{slug}.json"

    resp = _api_request(api_url, "Shopify API", parsed.netloc)
    if resp is None:
        return None

    try:
        if resp.status_code != 200:
            log.debug("[Competitor] Shopify JSON API returned %d for %s", resp.status_code, parsed.netloc)
            return None
        data = resp.json()
    except (requests.RequestException, ValueError) as e:
        log.debug("[Competitor] Shopify JSON API failed for %s: %s", parsed.netloc, e)
        return None

    product = data.get("product", {})
    variants = product.get("variants", [])
    if not variants:
        return None

    # Use the cheapest variant price
    cheapest: float | None = None
    for v in variants:
        raw = v.get("price")
        if raw:
            p = _parse_price(str(raw))
            if p and p > 0 and (cheapest is None or p < cheapest):
                cheapest = p

    if cheapest:
        log.info("[Competitor] %s → $%.2f (Shopify JSON API)", parsed.netloc, cheapest)
    return cheapest


def scrape_competitor_price(url: str) -> float | None:
    """
    Scrape price from a competitor product page (WooCommerce or Shopify).

    Strategy (tries each in order, stops on first success):
      1. HTML scraping (auto-retries with CloudScraper on Cloudflare 403)
      2. WooCommerce Store API (/wp-json/wc/store/v1/products?slug=...)
      3. Shopify Product JSON API (/products/<slug>.json)

    Returns the price as a float, or None if all methods fail.
    """
    domain = urlparse(url).netloc
    delay = random.uniform(0.3, 0.8)
    time.sleep(delay)

    try:
        price = _scrape_via_html(url)
        if price is not None:
            return price
    except requests.exceptions.Timeout:
        log.warning("[Competitor] %s timed out (HTML)", domain)
    except requests.exceptions.ConnectionError as e:
        log.warning("[Competitor] %s connection error (HTML): %s", domain, _short_error(e))
    except requests.exceptions.SSLError as e:
        log.warning("[Competitor] %s SSL error: %s", domain, _short_error(e))
    except Exception as e:
        log.warning("[Competitor] %s unexpected error (HTML): %s", domain, e)

    log.info("[Competitor] HTML failed for %s, trying APIs...", domain)

    try:
        price = _scrape_via_wc_api(url)
        if price is not None:
            return price
    except Exception as e:
        log.debug("[Competitor] %s WC API error: %s", domain, e)

    try:
        price = _scrape_via_shopify_api(url)
        if price is not None:
            return price
    except Exception as e:
        log.debug("[Competitor] %s Shopify API error: %s", domain, e)

    log.warning("[Competitor] No price found on %s (all methods failed)", domain)
    return None


def _short_error(e: Exception) -> str:
    """Extract a concise error message without the full traceback."""
    msg = str(e)
    if len(msg) > 120:
        return msg[:120] + "..."
    return msg


def scrape_competitor_prices(urls: list[str]) -> list[tuple[str, float | None]]:
    """Scrape prices from multiple competitor URLs (parallel when 2+)."""
    if len(urls) <= 1:
        if not urls:
            return []
        try:
            return [(urls[0], scrape_competitor_price(urls[0]))]
        except Exception as e:
            log.warning("[Competitor] Error scraping %s: %s", urlparse(urls[0]).netloc, _short_error(e))
            return [(urls[0], None)]

    from concurrent.futures import ThreadPoolExecutor, as_completed
    results: list[tuple[str, float | None]] = []
    with ThreadPoolExecutor(max_workers=min(len(urls), 5)) as ex:
        futures = {ex.submit(scrape_competitor_price, u): u for u in urls}
        for fut in as_completed(futures):
            url = futures[fut]
            try:
                results.append((url, fut.result()))
            except Exception as e:
                log.warning("[Competitor] Error scraping %s: %s", urlparse(url).netloc, _short_error(e))
                results.append((url, None))
    return results


def get_cheapest_competitor_price(urls: list[str]) -> tuple[float | None, str]:
    """Scrape all competitor URLs and return (cheapest_price, source_url)."""
    results = scrape_competitor_prices(urls)
    cheapest: float | None = None
    source = ""
    for url, price in results:
        if price is not None and (cheapest is None or price < cheapest):
            cheapest = price
            source = url
    return cheapest, source


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("Usage: python competitor_scraper.py <product_url>")
        sys.exit(1)
    url = sys.argv[1]
    log.info("Scraping: %s", url)
    price = scrape_competitor_price(url)
    if price:
        log.info("Price: $%.2f", price)
    else:
        log.warning("No price found")
