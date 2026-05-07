#!/usr/bin/env python3
"""
Standalone WooCommerce price scraper.

Usage:
    python scrape_wc_price.py <product_url>
    python scrape_wc_price.py  # uses default URL

Tries 3 methods in order:
  1. HTML selectors (p.price, bdi, meta tags)
  2. WooCommerce Store API (/wp-json/wc/store/v1/products?slug=...)
  3. Direct page meta tags
"""
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).parent.parent))

import cloudscraper
import requests
from bs4 import BeautifulSoup

from config import PROXY_ROTATION_ENABLED, PROXY_LIST

DEFAULT_URL = "https://keys4us.com/product/microsoft-office-2024-professional-plus-for-windows/"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate, br",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
    "Sec-Ch-Ua": '"Chromium";v="131", "Not_A Brand";v="24"',
    "Sec-Ch-Ua-Mobile": "?0",
    "Sec-Ch-Ua-Platform": '"Windows"',
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Upgrade-Insecure-Requests": "1",
}

TIMEOUT = 25


def _get_proxies() -> dict | None:
    if PROXY_ROTATION_ENABLED and PROXY_LIST:
        import random
        proxy_url = random.choice(PROXY_LIST)
        print(f"  Using proxy: {proxy_url[:30]}...")
        return {"http": proxy_url, "https": proxy_url}
    return None

WC_SELECTORS = [
    "p.price ins .woocommerce-Price-amount bdi",
    "p.price .woocommerce-Price-amount bdi",
    "span.woocommerce-Price-amount bdi",
    ".summary p.price bdi",
    ".product p.price bdi",
    "p.price ins",
    "p.price",
]


def parse_price(text: str) -> float | None:
    if not text:
        return None
    cleaned = re.sub(r"[^\d.,]", "", text.strip())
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


def extract_slug(url: str) -> str | None:
    path = urlparse(url).path.rstrip("/")
    parts = path.split("/")
    return parts[-1] if len(parts) >= 2 else None


def method0_cloudscraper(url: str) -> dict | None:
    """Cloudflare bypass using cloudscraper."""
    print(f"\n[Method 0] CloudScraper (Cloudflare bypass): {url}")
    proxies = _get_proxies()
    try:
        scraper = cloudscraper.create_scraper(browser={"browser": "chrome", "platform": "windows", "mobile": False})
        resp = scraper.get(url, proxies=proxies, timeout=TIMEOUT)
        print(f"  HTTP {resp.status_code}")
        if resp.status_code != 200:
            print(f"  FAILED: HTTP {resp.status_code}")
            return None
    except Exception as e:
        print(f"  FAILED: {e}")
        return None

    soup = BeautifulSoup(resp.text, "html.parser")

    title_tag = soup.find("title")
    if title_tag and "just a moment" in (title_tag.get_text() or "").lower():
        print("  BLOCKED: Cloudflare challenge page (not bypassed)")
        return None

    product_name = ""
    h1 = soup.find("h1", class_="product_title") or soup.find("h1")
    if h1:
        product_name = h1.get_text(strip=True)
        print(f"  Product: {product_name}")

    for selector in WC_SELECTORS:
        el = soup.select_one(selector)
        if el:
            price = parse_price(el.get_text())
            if price and price > 0:
                print(f"  FOUND: €{price:.2f}  (selector: {selector})")
                return {"price": price, "method": f"CloudScraper ({selector})", "product": product_name}

    meta = soup.find("meta", {"property": "product:price:amount"})
    if meta and meta.get("content"):
        price = parse_price(meta["content"])
        if price and price > 0:
            currency_tag = soup.find("meta", {"property": "product:price:currency"})
            currency = currency_tag["content"].strip() if currency_tag else "?"
            print(f"  FOUND: {currency} {price:.2f}  (meta: product:price:amount)")
            return {"price": price, "method": "CloudScraper meta", "product": product_name, "currency": currency}

    print("  Page loaded but no WooCommerce price found")
    return None


def method1_html(url: str) -> dict | None:
    """HTML scraping with WooCommerce CSS selectors + meta tags."""
    print(f"\n[Method 1] HTML scraping (requests): {url}")
    proxies = _get_proxies()
    try:
        resp = requests.get(url, headers=HEADERS, proxies=proxies, timeout=TIMEOUT)
        resp.raise_for_status()
    except requests.RequestException as e:
        print(f"  FAILED: {e}")
        return None

    soup = BeautifulSoup(resp.text, "html.parser")

    title_tag = soup.find("title")
    if title_tag and "just a moment" in (title_tag.get_text() or "").lower():
        print("  BLOCKED: Cloudflare detected")
        return None

    product_name = ""
    h1 = soup.find("h1", class_="product_title") or soup.find("h1")
    if h1:
        product_name = h1.get_text(strip=True)
        print(f"  Product: {product_name}")

    for selector in WC_SELECTORS:
        el = soup.select_one(selector)
        if el:
            price = parse_price(el.get_text())
            if price and price > 0:
                print(f"  FOUND: €{price:.2f}  (selector: {selector})")
                return {"price": price, "method": f"HTML ({selector})", "product": product_name}

    meta = soup.find("meta", {"property": "product:price:amount"})
    if meta and meta.get("content"):
        price = parse_price(meta["content"])
        if price and price > 0:
            currency_tag = soup.find("meta", {"property": "product:price:currency"})
            currency = currency_tag["content"].strip() if currency_tag else "?"
            print(f"  FOUND: {currency} {price:.2f}  (meta: product:price:amount)")
            return {"price": price, "method": "HTML meta", "product": product_name, "currency": currency}

    print("  No price found via HTML")
    return None


def method2_wc_api(url: str) -> dict | None:
    """WooCommerce Store API."""
    slug = extract_slug(url)
    if not slug:
        print("\n[Method 2] WC Store API: can't extract slug")
        return None

    parsed = urlparse(url)
    api_url = f"{parsed.scheme}://{parsed.netloc}/wp-json/wc/store/v1/products?slug={slug}"
    print(f"\n[Method 2] WC Store API: {api_url}")
    proxies = _get_proxies()

    try:
        resp = requests.get(api_url, headers={"User-Agent": HEADERS["User-Agent"], "Accept": "application/json"}, proxies=proxies, timeout=TIMEOUT)
        if resp.status_code != 200:
            print(f"  HTTP {resp.status_code}")
            return None
        data = resp.json()
    except (requests.RequestException, ValueError) as e:
        print(f"  FAILED: {e}")
        return None

    if not data:
        print("  Empty response")
        return None

    product = data[0] if isinstance(data, list) else data
    name = product.get("name", "")
    prices = product.get("prices", {})
    currency = prices.get("currency_code", "?")
    raw_price = prices.get("price") or prices.get("sale_price") or prices.get("regular_price") or ""

    if not raw_price:
        print("  No price in API response")
        return None

    try:
        minor_units = int(prices.get("currency_minor_unit", 2))
        price = round(int(raw_price) / (10 ** minor_units), 2)
    except (ValueError, TypeError):
        price = parse_price(str(raw_price))

    if price and price > 0:
        reg_raw = prices.get("regular_price", "")
        try:
            reg_price = round(int(reg_raw) / (10 ** minor_units), 2) if reg_raw else None
        except (ValueError, TypeError):
            reg_price = None

        print(f"  Product: {name}")
        if reg_price and reg_price != price:
            print(f"  Regular: {currency} {reg_price:.2f}")
            print(f"  Sale:    {currency} {price:.2f}")
        else:
            print(f"  Price:   {currency} {price:.2f}")
        return {"price": price, "method": "WC Store API", "product": name, "currency": currency}

    print("  No valid price")
    return None


def method3_wc_rest(url: str) -> dict | None:
    """WooCommerce REST API v3 (public, no auth — may not be available)."""
    slug = extract_slug(url)
    if not slug:
        return None

    parsed = urlparse(url)
    api_url = f"{parsed.scheme}://{parsed.netloc}/wp-json/wc/v3/products?slug={slug}"
    print(f"\n[Method 3] WC REST v3 API: {api_url}")
    proxies = _get_proxies()

    try:
        resp = requests.get(api_url, headers={"User-Agent": HEADERS["User-Agent"], "Accept": "application/json"}, proxies=proxies, timeout=TIMEOUT)
        if resp.status_code in (401, 403):
            print(f"  HTTP {resp.status_code} (auth required — not public)")
            return None
        if resp.status_code != 200:
            print(f"  HTTP {resp.status_code}")
            return None
        data = resp.json()
    except (requests.RequestException, ValueError) as e:
        print(f"  FAILED: {e}")
        return None

    if not data:
        print("  Empty response")
        return None

    product = data[0] if isinstance(data, list) else data
    name = product.get("name", "")
    price_str = product.get("price") or product.get("sale_price") or product.get("regular_price") or ""
    price = parse_price(str(price_str))
    if price and price > 0:
        print(f"  Product: {name}")
        print(f"  Price:   €{price:.2f}")
        return {"price": price, "method": "WC REST v3", "product": name}

    print("  No valid price")
    return None


def scrape(url: str) -> dict | None:
    """Run all methods in order, return first success."""
    domain = urlparse(url).netloc
    print(f"{'='*60}")
    print(f"Scraping WooCommerce price: {domain}")
    print(f"URL: {url}")
    print(f"{'='*60}")

    result = method0_cloudscraper(url)
    if result:
        return result

    result = method1_html(url)
    if result:
        return result

    result = method2_wc_api(url)
    if result:
        return result

    result = method3_wc_rest(url)
    if result:
        return result

    print(f"\nAll methods failed for {domain}")
    return None


def main() -> None:
    url = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_URL
    result = scrape(url)

    print(f"\n{'='*60}")
    if result:
        print(f"RESULT: €{result['price']:.2f}")
        print(f"Method: {result['method']}")
        if result.get("product"):
            print(f"Product: {result['product']}")
        if result.get("currency"):
            print(f"Currency: {result['currency']}")
    else:
        print("RESULT: No price found")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()
