"""
Validation and security helpers.
"""
import re
from pathlib import Path
from urllib.parse import urlparse


# Bounds
MAX_COMPETITOR_IDS = 50
MIN_PRICE = 0.0
MAX_PRICE = 999_999.99
BEAT_AMOUNT_MIN = 0.0
BEAT_AMOUNT_MAX = 999.99
REQUEST_TIMEOUT_MIN = 5
REQUEST_TIMEOUT_MAX = 120
URL_MAX_LEN = 2048
PROXY_URL_MAX_LEN = 512
ALLOWED_URL_SCHEMES = ("http", "https")
ALLOWED_PROXY_SCHEMES = ("http", "https", "socks4", "socks5")


class ValidationError(ValueError):
    """Raised when validation fails."""

    pass


def validate_url(url: str) -> str:
    """Validate and return sanitized URL. Raises ValidationError if invalid."""
    if not url or not isinstance(url, str):
        raise ValidationError("URL is required")
    url = url.strip()
    if len(url) > URL_MAX_LEN:
        raise ValidationError("URL too long")
    parsed = urlparse(url)
    if parsed.scheme not in ALLOWED_URL_SCHEMES:
        raise ValidationError("URL must use http or https")
    if not parsed.netloc:
        raise ValidationError("URL must have a host")
    # Reject potentially dangerous schemes in netloc
    if ":" in parsed.netloc and "@" not in parsed.netloc:
        raise ValidationError("Invalid URL format")
    return url


def validate_csv_path(csv_path: str) -> Path:
    """Validate CSV path; prevent path traversal. Raises ValidationError if invalid."""
    if not csv_path or not isinstance(csv_path, str):
        raise ValidationError("CSV path is required")
    s = csv_path.strip()
    if len(s) > 4096:
        raise ValidationError("Path too long")
    if ".." in s:
        try:
            Path(s).resolve().relative_to(Path.cwd().resolve())
        except ValueError:
            raise ValidationError("Path traversal not allowed")
    return Path(s).resolve()




def validate_price(value: float | None) -> float | None:
    """Validate price. Returns None if input is None, else validated float."""
    if value is None:
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ValidationError("Price must be a number")
    if not MIN_PRICE <= v <= MAX_PRICE:
        raise ValidationError(f"Price must be between {MIN_PRICE} and {MAX_PRICE}")
    return round(v, 2)


def validate_discount(value: float) -> float:
    """Validate discount (0-99 = percent). Returns 0 if invalid."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.0
    if v < 0 or v >= 100:
        return 0.0
    return round(v, 2)


def validate_beat_amount(value: float) -> float:
    """Validate beat amount. Raises ValidationError if invalid."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ValidationError("Beat amount must be a number")
    if not BEAT_AMOUNT_MIN <= v <= BEAT_AMOUNT_MAX:
        raise ValidationError(f"Beat amount must be between {BEAT_AMOUNT_MIN} and {BEAT_AMOUNT_MAX}")
    return round(v, 2)


def validate_proxy_url(proxy_url: str) -> str:
    """Validate proxy URL. Raises ValidationError if invalid."""
    if not proxy_url or not isinstance(proxy_url, str):
        raise ValidationError("Proxy URL is required")
    s = proxy_url.strip()
    if len(s) > PROXY_URL_MAX_LEN:
        raise ValidationError("Proxy URL too long")
    parsed = urlparse(s)
    if parsed.scheme not in ALLOWED_PROXY_SCHEMES:
        raise ValidationError(f"Proxy scheme must be one of {ALLOWED_PROXY_SCHEMES}")
    if not parsed.netloc:
        raise ValidationError("Proxy URL must have a host")
    return s


def validate_request_timeout(value: int | float) -> int:
    """Validate request timeout. Raises ValidationError if invalid."""
    try:
        v = int(float(value))
    except (TypeError, ValueError):
        raise ValidationError("Timeout must be a number")
    if not REQUEST_TIMEOUT_MIN <= v <= REQUEST_TIMEOUT_MAX:
        raise ValidationError(f"Timeout must be between {REQUEST_TIMEOUT_MIN} and {REQUEST_TIMEOUT_MAX}")
    return v


def sanitize_user_agent(ua: str, max_len: int = 512) -> str:
    """Sanitize User-Agent string. Remove control chars."""
    if not ua or not isinstance(ua, str):
        return "Python-requests/2.31"
    s = "".join(c for c in ua[:max_len] if ord(c) >= 32 and ord(c) != 127)
    return s.strip() or "Python-requests/2.31"



MAX_OFFER_ID = 9_999_999_999


def parse_offer_ids(s: str) -> list[int]:
    """Parse comma-separated AllKeyShop offer IDs. Supports large IDs."""
    if not s or not isinstance(s, str):
        return []
    ids = []
    for part in re.sub(r"\s+", "", s).split(","):
        if part.isdigit():
            i = int(part)
            if 1 <= i <= MAX_OFFER_ID and i not in ids:
                ids.append(i)
        if len(ids) >= MAX_COMPETITOR_IDS:
            break
    return ids
