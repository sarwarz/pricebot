#!/usr/bin/env python3
"""
Test proxy rotation — makes multiple requests and shows actual IP + location.
Usage: python test_proxy.py [count]    (default: 5 requests)
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import requests

from config import PROXY_ROTATION_ENABLED, PROXY_LIST, REQUEST_TIMEOUT

IP_CHECK_URL = "https://ip.decodo.com/json"


def get_ip_info(proxy_url: str | None = None) -> dict:
    proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else None
    resp = requests.get(IP_CHECK_URL, proxies=proxies, timeout=REQUEST_TIMEOUT)
    data = resp.json()
    return {
        "ip": data.get("proxy", {}).get("ip", "?"),
        "country": data.get("country", {}).get("code", "?"),
        "city": data.get("city", {}).get("name", "?"),
        "isp": data.get("isp", {}).get("isp", "?"),
    }


def main():
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 5

    print("=== Proxy Rotation Test ===\n")
    print(f"Rotation enabled: {PROXY_ROTATION_ENABLED}")
    print(f"Proxy list: {len(PROXY_LIST)} endpoint(s)")

    print(f"\n--- Your real IP (no proxy) ---")
    try:
        info = get_ip_info()
        print(f"  IP: {info['ip']}  |  {info['city']}, {info['country']}  |  ISP: {info['isp']}")
        real_ip = info["ip"]
    except Exception as e:
        print(f"  Error: {e}")
        real_ip = None

    if not PROXY_LIST:
        print("\nNo proxies configured. Set PROXY_LIST in .env")
        return

    proxy = PROXY_LIST[0]
    print(f"\n--- {count} requests via proxy ---")
    ips = []
    for i in range(1, count + 1):
        try:
            info = get_ip_info(proxy)
            ips.append(info["ip"])
            match = " *** SAME AS REAL!" if info["ip"] == real_ip else ""
            print(f"  #{i:>2}: {info['ip']:<16}  {info['city']}, {info['country']}  |  ISP: {info['isp']}{match}")
        except Exception as e:
            print(f"  #{i:>2}: ERROR — {e}")

    unique = set(ips)
    print(f"\n--- Summary ---")
    print(f"  Total requests: {count}")
    print(f"  Unique IPs:     {len(unique)}")
    if len(unique) > 1:
        print("  Rotation:       WORKING")
    elif len(unique) == 1 and ips and ips[0] != real_ip:
        print("  Rotation:       STATIC (1 proxy IP, different from real)")
    else:
        print("  Rotation:       NOT WORKING")


if __name__ == "__main__":
    main()
