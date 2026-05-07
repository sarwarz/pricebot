"""Update WooCommerce product prices via REST API with retry logic."""
import time

from woocommerce import API

from config import WC_URL, WC_CONSUMER_KEY, WC_CONSUMER_SECRET
from logger import get_logger

log = get_logger(__name__)

_MAX_RETRIES = 3
_RETRY_BACKOFF = (2, 5, 10)
_RETRYABLE_STATUSES = {403, 429, 500, 502, 503, 504}


def get_client() -> API:
    """Return WooCommerce API client."""
    return API(
        url=WC_URL,
        consumer_key=WC_CONSUMER_KEY,
        consumer_secret=WC_CONSUMER_SECRET,
        version="wc/v3",
        timeout=20,
        query_string_auth=True,
    )


def _safe_json(resp) -> dict | None:
    """Parse JSON response, return None on decode error."""
    ct = resp.headers.get("content-type", "")
    if "application/json" not in ct:
        return None
    try:
        return resp.json()
    except Exception:
        return None


def _request_with_retry(method: str, endpoint: str, data: dict | None = None, params: dict | None = None) -> tuple[int, dict | None]:
    """
    Make a WooCommerce API request with automatic retry on transient errors.
    Returns (status_code, json_body_or_None).
    """
    wc = get_client()
    last_status = 0
    for attempt in range(_MAX_RETRIES):
        try:
            if method == "GET":
                resp = wc.get(endpoint, params=params)
            elif method == "PUT":
                resp = wc.put(endpoint, data)
            else:
                resp = wc.get(endpoint, params=params)

            last_status = resp.status_code
            if resp.status_code == 200:
                return resp.status_code, _safe_json(resp)

            if resp.status_code not in _RETRYABLE_STATUSES or attempt == _MAX_RETRIES - 1:
                return resp.status_code, None

            wait = _RETRY_BACKOFF[min(attempt, len(_RETRY_BACKOFF) - 1)]
            log.debug("[WooCommerce] %s %s returned %d, retry %d/%d in %ds",
                      method, endpoint, resp.status_code, attempt + 1, _MAX_RETRIES, wait)
            time.sleep(wait)

        except Exception as e:
            if attempt == _MAX_RETRIES - 1:
                log.error("[WooCommerce] %s %s failed after %d attempts: %s", method, endpoint, _MAX_RETRIES, e)
                return 0, None
            wait = _RETRY_BACKOFF[min(attempt, len(_RETRY_BACKOFF) - 1)]
            log.debug("[WooCommerce] %s %s error, retry %d/%d in %ds: %s",
                      method, endpoint, attempt + 1, _MAX_RETRIES, wait, e)
            time.sleep(wait)

    return last_status, None


def get_product(product_id: int) -> dict | None:
    """Fetch product by ID with retry."""
    status, body = _request_with_retry("GET", f"products/{product_id}")
    if status != 200:
        log.warning("[WooCommerce] Fetch product %s failed (status %d)", product_id, status)
    return body


def get_product_by_sku(sku: str) -> dict | None:
    """Fetch product by SKU. Used by woocommerce_scraper."""
    status, body = _request_with_retry("GET", "products", params={"sku": sku})
    if status == 200 and body:
        if isinstance(body, list) and body:
            return body[0]
    return None


def update_product_price(product_id: int, price: str, use_sale_price: bool = False) -> dict | None:
    """
    Update product regular or sale price with retry.
    Returns API response dict or None on error.
    """
    log.info("[WooCommerce] Updating product %s to $%s", product_id, price)
    data = {"regular_price": str(price)} if not use_sale_price else {"sale_price": str(price)}
    status, body = _request_with_retry("PUT", f"products/{product_id}", data=data)
    if status == 200 and body:
        log.info("[WooCommerce] Product %s updated successfully", product_id)
        return body
    log.error("[WooCommerce] Update failed for product %s (status %d)", product_id, status)
    return None
