"""Configuration for the scrape bot."""
import os
from pathlib import Path

from dotenv import load_dotenv

from utils.validators import sanitize_user_agent, validate_proxy_url, validate_request_timeout

# Load .env file from project root
load_dotenv(Path(__file__).parent / ".env")

# WooCommerce API
WC_URL = (os.getenv("WC_URL") or "").strip().rstrip("/")
WC_CONSUMER_KEY = (os.getenv("WC_CONSUMER_KEY") or "").strip()
WC_CONSUMER_SECRET = (os.getenv("WC_CONSUMER_SECRET") or "").strip()
WC_AUTO_UPDATE = (os.getenv("WC_AUTO_UPDATE") or "false").lower() in ("true", "1", "yes")

# WordPress Application Password (for CTX Feed API)
WP_APP_USER = (os.getenv("WP_APP_USER") or "").strip()
WP_APP_PASSWORD = (os.getenv("WP_APP_PASSWORD") or "").strip()

# Your AllKeyShop merchant ID (for offer ownership verification)
try:
    MERCHANT_ID = int(os.getenv("MERCHANT_ID", "0"))
except (TypeError, ValueError):
    MERCHANT_ID = 0

# Detailed price analysis logs (default: false)
DETAILED_LOG = (os.getenv("DETAILED_LOG") or "false").lower() in ("true", "1", "yes")

# Crawl tracker: measure AllKeyShop feed crawl delay (default: true)
CRAWL_TRACKER_ENABLED = (os.getenv("CRAWL_TRACKER_ENABLED") or "true").lower() in ("true", "1", "yes")

# Scraper
_DEFAULT_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
USER_AGENT = sanitize_user_agent(os.getenv("USER_AGENT", _DEFAULT_UA))

# Request timeout (seconds)
try:
    REQUEST_TIMEOUT = validate_request_timeout(os.getenv("REQUEST_TIMEOUT", "15"))
except ValueError:
    REQUEST_TIMEOUT = 15

# Proxy rotation (enable/disable)
PROXY_ROTATION_ENABLED = (os.getenv("PROXY_ROTATION_ENABLED") or "false").lower() in ("true", "1", "yes")

# Continuous check interval (seconds); AllKeyShop updates ~5 min
CHECK_INTERVAL = max(30, int(float(os.getenv("CHECK_INTERVAL", "300"))))

# Parallel scraping: max concurrent requests
MAX_WORKERS = max(1, min(10, int(float(os.getenv("MAX_WORKERS", "3")))))

# Watchdog mode: auto-reduce scraping frequency when competitor price is stable
WATCHDOG_THRESHOLD_HOURS = max(1, float(os.getenv("WATCHDOG_THRESHOLD_HOURS", "6")))
WATCHDOG_INTERVAL = max(60, int(float(os.getenv("WATCHDOG_INTERVAL", "1800"))))

# Telegram notifications
TELEGRAM_BOT_TOKEN = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
TELEGRAM_CHAT_ID = (os.getenv("TELEGRAM_CHAT_ID") or "").strip()
TELEGRAM_ENABLED = (os.getenv("TELEGRAM_ENABLED") or "false").lower() in ("true", "1", "yes")
TELEGRAM_COOLDOWN = max(60, int(float(os.getenv("TELEGRAM_COOLDOWN", "600"))))

# Decodo Scraper API
SCRAPER_API_ENABLED = (os.getenv("SCRAPER_API_ENABLED") or "false").lower() in ("true", "1", "yes")
SCRAPER_API_URL = (os.getenv("SCRAPER_API_URL") or "https://scraper-api.decodo.com/v2/scrape").strip()
SCRAPER_API_AUTH = (os.getenv("SCRAPER_API_AUTH") or "").strip()
SCRAPER_API_TIMEOUT = max(30, int(float(os.getenv("SCRAPER_API_TIMEOUT", "90"))))

# Price history file path
PRICE_HISTORY_FILE = Path(__file__).parent / "data" / (os.getenv("PRICE_HISTORY_FILE", "price_history.json"))

# Proxy list: validated URLs only
_PROXY_RAW = (os.getenv("PROXY_LIST") or "").replace("\n", ",")
PROXY_LIST = []
for p in _PROXY_RAW.split(","):
    s = p.strip()
    if s:
        try:
            PROXY_LIST.append(validate_proxy_url(s))
        except ValueError:
            pass
