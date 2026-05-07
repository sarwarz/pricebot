"""
Shared proxy utilities — rotation, IP lookup via ip.decodo.com/json.
"""
import random
from urllib.parse import urlparse

import requests

from config import PROXY_ROTATION_ENABLED, PROXY_LIST, REQUEST_TIMEOUT
from logger import get_logger

log = get_logger(__name__)

_IP_CHECK_URL = "https://ip.decodo.com/json"


def get_proxies() -> tuple[dict, str] | tuple[None, str]:
    """
    Pick a random proxy from the list.
    Returns (proxies_dict, proxy_url) or (None, '') if disabled.
    """
    if not PROXY_ROTATION_ENABLED or not PROXY_LIST:
        return None, ""
    proxy_url = random.choice(PROXY_LIST)
    return {"http": proxy_url, "https": proxy_url}, proxy_url


def resolve_proxy_ip(proxy_url: str) -> str:
    """
    Resolve actual proxy IP + country via ip.decodo.com/json.
    Returns label like '198.190.7.180 (US)' or 'unknown' on error.
    """
    if not proxy_url:
        return "direct"
    try:
        proxies = {"http": proxy_url, "https": proxy_url}
        resp = requests.get(_IP_CHECK_URL, proxies=proxies, timeout=min(REQUEST_TIMEOUT, 10))
        if resp.status_code == 200:
            data = resp.json()
            ip = data.get("proxy", {}).get("ip", "?")
            country = data.get("country", {}).get("code", "?")
            city = data.get("city", {}).get("name", "")
            if city:
                return f"{ip} ({country}/{city})"
            return f"{ip} ({country})"
    except Exception:
        pass
    try:
        parsed = urlparse(proxy_url)
        return f"{parsed.hostname}:{parsed.port}"
    except Exception:
        return "proxy"


def get_proxies_with_label() -> tuple[dict, str] | tuple[None, str]:
    """
    Pick a random proxy and resolve its actual IP + location.
    Returns (proxies_dict, label) or (None, 'direct').
    """
    proxies, proxy_url = get_proxies()
    if not proxies:
        return None, "direct"
    label = resolve_proxy_ip(proxy_url)
    return proxies, label
