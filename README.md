# Price Scrape Bot – Competitive Beat by Offer ID + Real-Time

Scrapes AllKeyShop product pages **and** competitor WooCommerce websites for real-time prices. Beats the **lowest price from either source** to ensure #1 position. Optional WooCommerce auto-update.

## Setup

### Create & activate virtual environment

```bash
# Create virtual environment
python -m venv venv

# Activate (macOS / Linux)
source venv/bin/activate

# Activate (Windows CMD)
venv\Scripts\activate

# Activate (Windows PowerShell)
venv\Scripts\Activate.ps1
```

### Install dependencies

```bash
pip install -r requirements.txt
cp .env.example .env   # edit with your WooCommerce credentials
```

## Product Manager CLI

Manage `products.csv` with guided prompts and validation — no manual CSV editing needed.

```bash
python products_cli.py              # Show help
python products_cli.py list         # Show all products in a table
python products_cli.py show 1       # Show product details for row 1
python products_cli.py add          # Add new product (guided prompts)
python products_cli.py edit 1       # Edit product at row 1
python products_cli.py delete 1     # Delete product (with confirmation)
python products_cli.py validate     # Check CSV for errors
```

## CSV Format (`products.csv`)

| Column                 | Required | Description                                          |
|------------------------|----------|------------------------------------------------------|
| `my_offer_id`          | Yes      | Your AllKeyShop offer ID (exact match for your product) |
| `competitor_offer_ids` | Yes      | Comma-separated competitor AllKeyShop offer IDs to beat |
| `scrap_url`            | Yes      | AllKeyShop product URL                               |
| `min_price`            | No       | Minimum price floor                                  |
| `max_price`            | No       | Maximum price ceiling (used when no competitor found) |
| `beat_amount`          | No       | Amount to undercut competitor by (default 0.01)      |
| `discount`             | No       | Your store discount % (e.g. 75 = 75% off)           |
| `product_id`           | No       | WooCommerce product ID (for `--update`)              |
| `competitor_urls`      | No       | Competitor product page URLs for real-time prices (pipe-separated) |
| `status`               | No       | `active` (default), `watchdog` (reduced frequency), or `disabled` (skipped). Auto-managed by watchdog mode |

### How to find offer IDs

1. Open your AllKeyShop product page
2. View page source → search for `gamePageTrans`
3. Inside `prices` array, each offer has an `"id"` field — that's the offer ID
4. Find **your** offer (match by your merchant name) → put its `"id"` in `my_offer_id`
5. Find **competitor** offers → put their `"id"`s in `competitor_offer_ids` (comma-separated)

### Why `my_offer_id` instead of merchant ID?

Some AllKeyShop pages have **multiple offers from the same merchant** (different editions like "Standard", "Retail", "Lifetime License"). Using `my_offer_id` ensures the bot targets your **exact** offer, not just the cheapest one under your merchant name.

### Example CSV

```csv
my_offer_id,competitor_offer_ids,scrap_url,min_price,max_price,beat_amount,discount,product_id,competitor_urls,status
135669983,"135652085,135717738",https://www.allkeyshop.com/blog/buy-...,10,15,0.01,75,9299,https://key-wrld.com/product/office-2021/,active
135669984,"134249137",https://www.allkeyshop.com/blog/buy-...,3,5,0.1,75,9296,https://site-a.com/product/x/|https://site-b.com/product/y/,watchdog
135669985,"134569553",https://www.allkeyshop.com/blog/buy-...,5,,0.01,0,9300,,disabled
```

- Row 1: `active` — checked every interval, beats competitors + real-time price
- Row 2: `watchdog` — competitor stable, checked every 30 min instead of every 5 min
- Row 3: `disabled` — completely skipped during bot runs

## Algorithm

1. Scrape offers from `scrap_url` (AllKeyShop — each offer has a unique `offer_id`)
2. Find your exact offer (by `my_offer_id`)
3. Find cheapest competitor on AllKeyShop (by `competitor_offer_ids`)
4. If `competitor_urls` provided, scrape real-time prices (with Cloudflare bypass via CloudScraper)
5. Beat the **LOWER** price (AllKeyShop vs real-time) — ensures you're always #1
6. Apply 3-tier pricing: `min_price` floor → beat price → `max_price` ceiling
7. If no competitor found, reset to `max_price` (maximize profit)
8. Update WooCommerce (with `--update`) → regenerate CTX Feed → track crawl delay

## Decodo Scraper API

Use [Decodo Scraper API](https://decodo.com) to fetch HTML via their service instead of direct requests. Helps avoid blocks, works with VPN, and handles Cloudflare.

Add to `.env`:

```env
SCRAPER_API_ENABLED=true
SCRAPER_API_URL=https://scraper-api.decodo.com/v2/scrape
SCRAPER_API_AUTH=Basic YOUR_BASE64_AUTH
SCRAPER_API_TIMEOUT=90
```

Get `SCRAPER_API_AUTH` from your Decodo dashboard (username:password Base64). When enabled, AllKeyShop and competitor scraping try Decodo first; if it fails, the bot falls back to direct/CloudScraper.

## Watchdog Mode

Automatically reduces scraping frequency when a competitor's price hasn't changed for a while, then resumes full-speed monitoring when it changes again.

### How it works

| Mode | Check frequency | When |
|------|----------------|------|
| **active** | Every `CHECK_INTERVAL` (default 30s) | Competitor is actively changing prices |
| **watchdog** | Every `WATCHDOG_INTERVAL` (default 30 min) | Competitor price stable for `WATCHDOG_THRESHOLD_HOURS` (default 6h) |
| **disabled** | Never | Manually disabled by you |

### Auto-switching

```
Active ──(stable 6h+)──→ Watchdog ──(price changes!)──→ Active
```

- **Active → Watchdog**: After 6 hours with no competitor price change, the bot automatically switches the row to `watchdog` in `products.csv` and logs:
  `[Active → Watchdog] Row 2: competitor stable for 6.2h, switching to watchdog`
- **Watchdog → Active**: When a watchdog check detects a price change, the bot switches back to `active` immediately:
  `[Watchdog → Active] Row 2: competitor price changed, resuming active monitoring`
- **Disabled**: Only set manually (via CLI or CSV edit). The bot never auto-disables.

### Configuration (`.env`)

| Variable | Default | Description |
|----------|---------|-------------|
| `WATCHDOG_THRESHOLD_HOURS` | `6` | Hours without competitor price change before switching to watchdog |
| `WATCHDOG_INTERVAL` | `1800` | Seconds between watchdog checks (default 30 min) |

## Telegram Error Notifications

Get real-time Telegram alerts when any error occurs (scraping failures, WooCommerce update errors, bot crashes).

### Setup

1. Create a bot via [@BotFather](https://t.me/BotFather) and copy the token
2. Get your chat ID (user, group, or channel like `@yourchannel`)
3. Add to `.env`:

```env
TELEGRAM_BOT_TOKEN=your_bot_token
TELEGRAM_CHAT_ID=@your_channel_or_chat_id
TELEGRAM_ENABLED=true
TELEGRAM_COOLDOWN=600
```

### Error Types

| Error | When |
|-------|------|
| `BLOCKED` | AllKeyShop returns 403 (IP banned) |
| `RATE_LIMITED` | AllKeyShop returns 429 (too many requests) |
| `TIMEOUT` | Request timed out |
| `CONNECTION` | Network/proxy connection failed |
| `SSL` | SSL/TLS certificate error |
| `PARSE_ERROR` | Page loaded but no offer data found |
| `WC_UPDATE_FAILED` | WooCommerce price update failed |
| `BOT_CRASH` | Unhandled exception crashed a run |

### Throttling

Duplicate errors (same row + error type) are suppressed for `TELEGRAM_COOLDOWN` seconds (default 600 = 10 min) to prevent spam.

## Run Commands

### Basic (dry run – no WooCommerce update)

```bash
python main.py products.csv
```

### Full commands

```bash
# Single run with WooCommerce auto-update
python main.py products.csv --update

# Continuous mode (every 5 min) with WooCommerce update
python main.py products.csv --continuous --update

# Continuous every 1 min, parallel scraping, WooCommerce update
python main.py products.csv --continuous --update --interval 60 --parallel

# Run in background (nohup)
nohup python main.py products.csv --continuous --update --interval 300 > bot.log 2>&1 &
```

### All flags

| Flag | Description |
|------|-------------|
| `-u, --update` | Enable WooCommerce auto-update |
| `--no-update` | Disable WooCommerce update (overrides .env) |
| `-d, --detail` | Show detailed price analysis logs (AllKeyShop + Real-time + Combined) |
| `-p, --parallel` | Scrape multiple URLs concurrently |
| `-w, --workers N` | Max parallel workers (default 3) |
| `-c, --continuous` | Run continuously, check every interval |
| `-i, --interval N` | Seconds between checks (default 300) |
| `--changes-only` | In continuous mode, only log when price changes |
| `-v, --verbose` | Enable debug logging |

## Price History

Competitor price changes are tracked in `price_history.json`:

```
COMPETITOR CHANGED LicenceHouse: $15.00 → $14.50
```

## Output

After each run a summary table shows the price source (AllKeyShop or Real-time):

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                              Price Summary                                    │
├────────────┬──────────┬──────────┬──────┬───────────┬──────────┬─────────────┤
│ Product ID │ Our Price│Beat Price│Disc %│Update $   │Comp $    │ Source      │
├────────────┼──────────┼──────────┼──────┼───────────┼──────────┼─────────────┤
│ 9299       │ $15.20   │ $14.99   │ 75%  │ $59.96    │ $15.00   │ Real-time   │
└────────────┴──────────┴──────────┴──────┴───────────┴──────────┴─────────────┘
```

## Standalone Tools

```bash
# Test competitor scraper (with Cloudflare bypass)
python -m scrapers.competitor_scraper "https://keys4us.com/product/office-2024/"

# Standalone WooCommerce price scraper
python tools/scrape_wc_price.py "https://keys4us.com/product/office-2024/"

# WooCommerce product price checker
python -m scrapers.woocommerce_scraper products.csv

# Test proxy rotation
python tools/test_proxy.py

# CTX Feed management
python -m integrations.ctxfeed_api list
python -m integrations.ctxfeed_api generate wf_feed_allkeyshopeuro
```

## .env Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `WC_URL` | — | WooCommerce store URL |
| `WC_CONSUMER_KEY` | — | WooCommerce REST API key |
| `WC_CONSUMER_SECRET` | — | WooCommerce REST API secret |
| `WC_AUTO_UPDATE` | `false` | Auto-update prices (same as `--update` flag) |
| `WP_APP_USER` | — | WordPress Application Password username |
| `WP_APP_PASSWORD` | — | WordPress Application Password |
| `MERCHANT_ID` | `0` | Your AllKeyShop merchant ID (safety check) |
| `DETAILED_LOG` | `false` | Show detailed price analysis logs |
| `CRAWL_TRACKER_ENABLED` | `true` | Track AllKeyShop crawl delay |
| `REQUEST_TIMEOUT` | `15` | HTTP request timeout in seconds |
| `CHECK_INTERVAL` | `300` | Seconds between continuous checks |
| `MAX_WORKERS` | `3` | Max parallel scraping workers |
| `WATCHDOG_THRESHOLD_HOURS` | `6` | Hours of stable price before switching to watchdog mode |
| `WATCHDOG_INTERVAL` | `1800` | Seconds between watchdog checks (default 30 min) |
| `TELEGRAM_BOT_TOKEN` | — | Telegram bot API token (from @BotFather) |
| `TELEGRAM_CHAT_ID` | — | Telegram chat/channel ID to send alerts to |
| `TELEGRAM_ENABLED` | `false` | Enable Telegram notifications |
| `TELEGRAM_COOLDOWN` | `600` | Seconds between duplicate alerts (anti-spam) |
| `SCRAPER_API_ENABLED` | `false` | Use Decodo Scraper API for AllKeyShop + competitor pages |
| `SCRAPER_API_URL` | `https://scraper-api.decodo.com/v2/scrape` | Decodo API endpoint |
| `SCRAPER_API_AUTH` | — | Basic auth (Base64 of username:password) |
| `SCRAPER_API_TIMEOUT` | `90` | Timeout in seconds for Decodo requests |
| `PROXY_ROTATION_ENABLED` | `false` | Enable proxy rotation |
| `PROXY_LIST` | — | Comma-separated proxy URLs |

## Project Structure

```
pythonbot/
├── main.py                              # Entry point
├── products_cli.py                      # Product CSV manager CLI
├── config.py                            # Configuration from .env
├── logger.py                            # Rich colorful logging
├── products.csv                         # Product list
├── .env                                 # Credentials & settings
│
├── scrapers/                            # All scraping modules
│   ├── allkeyshop_scraper.py            #   AllKeyShop offer scraper
│   ├── competitor_scraper.py            #   Real-time competitor prices (CF bypass)
│   └── woocommerce_scraper.py           #   WooCommerce product price checker
│
├── analysis/                            # Price logic
│   ├── price_analyzer.py                #   Competitive beat algorithm
│   ├── position_tracker.py              #   Offer rank by price
│   └── price_history.py                 #   Competitor price change tracking
│
├── integrations/                        # External API clients
│   ├── woocommerce_api.py               #   WooCommerce REST API
│   ├── ctxfeed_api.py                   #   CTX Feed API (list/regenerate)
│   ├── telegram_notifier.py             #   Telegram error & price alerts
│   ├── scraper_api.py                   #   Decodo Scraper API client
│   └── proxy_utils.py                   #   Proxy rotation & IP lookup
│
├── utils/                               # Shared utilities
│   ├── validators.py                    #   Input validation
│   └── user_agents.py                   #   User-Agent rotation
│
├── tracking/                            # Monitoring
│   └── crawl_tracker.py                 #   AllKeyShop crawl delay tracker
│
├── tools/                               # Standalone scripts
│   ├── scrape_wc_price.py               #   WooCommerce price scraper
│   └── test_proxy.py                    #   Proxy rotation tester
│
└── data/                                # Generated data (gitignored)
    ├── price_history.json
    └── crawl_tracker.json
```
