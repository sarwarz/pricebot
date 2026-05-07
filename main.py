#!/usr/bin/env python3
"""
Scrape AllKeyShop prices + optional real-time competitor website prices.
Run competitive beat algorithm using offer IDs. Optional WooCommerce auto-update.
"""
import csv
import argparse
import signal
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from config import (
    CHECK_INTERVAL,
    CRAWL_TRACKER_ENABLED,
    DETAILED_LOG,
    MAX_WORKERS,
    PRICE_HISTORY_FILE,
    WC_AUTO_UPDATE,
    WATCHDOG_INTERVAL,
    WATCHDOG_THRESHOLD_HOURS,
)
from scrapers.allkeyshop_scraper import ScrapeError, scrape_allkeyshop
from scrapers.competitor_scraper import scrape_competitor_prices
from tracking.crawl_tracker import check_crawl, get_avg_delay, record_update
from integrations.ctxfeed_api import generate_feed
from logger import log
from analysis.price_analyzer import PriceRecommendation, analyze as analyze_price
from analysis.price_history import (
    detect_change,
    get_stable_hours,
    is_watchdog_check_due,
    load as load_history,
    save as save_history,
    should_switch_to_watchdog,
    update_history,
)
from utils.validators import (
    ValidationError,
    parse_offer_ids,
    validate_beat_amount,
    validate_csv_path,
    validate_discount,
    validate_price,
    validate_url,
)
from integrations.telegram_notifier import alert_error
from integrations.woocommerce_api import get_product, update_product_price
from rich.console import Console
from rich.table import Table


_detailed_log = DETAILED_LOG

_STATUS_ACTIVE = "active"
_STATUS_WATCHDOG = "watchdog"
_STATUS_DISABLED = "disabled"


def _normalize_status(raw: str) -> str:
    """Normalize status value, backward compatible with true/false."""
    val = raw.strip().lower()
    if val in (_STATUS_ACTIVE, "true", "1", "yes", "on", ""):
        return _STATUS_ACTIVE
    if val == _STATUS_WATCHDOG:
        return _STATUS_WATCHDOG
    if val in (_STATUS_DISABLED, "false", "0", "no", "off"):
        return _STATUS_DISABLED
    return _STATUS_ACTIVE


def _apply_discount(price_after_discount: float, discount_pct: float) -> float:
    """Convert price-after-discount to price-to-set. discount_pct: 75 = 75% off."""
    if discount_pct <= 0 or discount_pct >= 100:
        return price_after_discount
    return round(price_after_discount / (1 - discount_pct / 100), 2)


def _update_csv_status(csv_path: Path, status_updates: dict[int, str]) -> None:
    """Write status changes back to the CSV file. row_idx is 2-based (matching CSV line numbers)."""
    if not status_updates:
        return
    with open(csv_path, encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fieldnames = reader.fieldnames
        rows = list(reader)
    if not fieldnames or "status" not in fieldnames:
        return
    for row_idx, new_status in status_updates.items():
        csv_row = row_idx - 2
        if 0 <= csv_row < len(rows):
            rows[csv_row]["status"] = new_status
    with open(csv_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _parse_competitor_urls(raw: str) -> list[str]:
    """Parse pipe-separated competitor URLs from CSV cell."""
    if not raw or not raw.strip():
        return []
    urls = []
    for part in raw.split("|"):
        u = part.strip()
        if u and u.startswith("http"):
            urls.append(u)
    return urls


def _process_row(
    url: str,
    my_offer_id: int,
    competitor_offer_ids: list[int],
    min_price: float | None,
    max_price: float | None,
    beat_amount: float,
    discount: float,
    competitor_urls: list[str],
    row_idx: int,
    offers_cache: dict[str, list] | None = None,
    comp_cache: dict[str, float | None] | None = None,
) -> tuple[str, PriceRecommendation | None, str] | None:
    """Process one row: use cache if available, else scrape AllKeyShop + competitor websites, analyze."""
    offers = None
    if offers_cache is not None and url in offers_cache:
        offers = offers_cache[url]
    else:
        try:
            offers = scrape_allkeyshop(url)
        except ScrapeError as e:
            if e.kind == ScrapeError.Kind.BLOCKED:
                log.error("Row %d: [red]BLOCKED[/] by AllKeyShop (403) — consider enabling proxy rotation or waiting", row_idx)
                alert_error(row_idx, "BLOCKED", "HTTP 403 — IP may be banned")
            elif e.kind == ScrapeError.Kind.RATE_LIMITED:
                log.error("Row %d: [red]RATE LIMITED[/] by AllKeyShop (429) — increase CHECK_INTERVAL or enable proxies", row_idx)
                alert_error(row_idx, "RATE_LIMITED", "HTTP 429 — slow down or enable proxies")
            elif e.kind == ScrapeError.Kind.TIMEOUT:
                log.warning("Row %d: AllKeyShop request timed out — will retry next run", row_idx)
                alert_error(row_idx, "TIMEOUT", "Request timed out")
            elif e.kind == ScrapeError.Kind.CONNECTION:
                log.warning("Row %d: Connection error to AllKeyShop — check network or proxy: %s", row_idx, e)
                alert_error(row_idx, "CONNECTION", str(e)[:200])
            elif e.kind == ScrapeError.Kind.SSL:
                log.error("Row %d: SSL/TLS error connecting to AllKeyShop: %s", row_idx, e)
                alert_error(row_idx, "SSL", str(e)[:200])
            elif e.kind == ScrapeError.Kind.PARSE_ERROR:
                log.warning("Row %d: AllKeyShop page returned no offer data — page may have changed or IP is soft-blocked", row_idx)
                alert_error(row_idx, "PARSE_ERROR", "No offer data — possible soft-block")
            else:
                log.error("Row %d: AllKeyShop scrape failed: %s", row_idx, e)
                alert_error(row_idx, e.kind.value, str(e)[:200])
            return None
        except Exception as e:
            log.exception("Row %d: Unexpected error scraping AllKeyShop: %s", row_idx, e)
            alert_error(row_idx, "UNEXPECTED", str(e)[:200])
            return None
    if not offers:
        log.warning("Row %d: No offers found on AllKeyShop (page loaded but no prices)", row_idx)
        return None

    if CRAWL_TRACKER_ENABLED:
        for offer in offers:
            if offer.offer_id == my_offer_id:
                check_crawl(my_offer_id, offer.price)
                break

    # Real-time competitor prices (from cache or scrape)
    realtime_prices: list[tuple[str, float]] | None = None
    if competitor_urls:
        if comp_cache is not None:
            realtime_prices = [(u, p) for u in competitor_urls if (p := comp_cache.get(u)) is not None]
        else:
            log.info("[Step 4a/6] Scraping %d competitor website(s) for real-time prices", len(competitor_urls))
            scraped = scrape_competitor_prices(competitor_urls)
            realtime_prices = [(u, p) for u, p in scraped if p is not None]
        if realtime_prices:
            cheapest_rt = min(p for _, p in realtime_prices)
            log.info("[Step 4a/6] Real-time cheapest: $%.2f from %d site(s)", cheapest_rt, len(realtime_prices))
        else:
            log.warning("[Step 4a/6] No prices found on competitor websites; using AllKeyShop only")
            realtime_prices = None

    log.info(
        "[Step 4b/6] Analyzing prices (my_offer=%d, competitor_ids=%s, realtime=%s)",
        my_offer_id, competitor_offer_ids, "yes" if realtime_prices else "no",
    )
    rec = analyze_price(
        offers,
        my_offer_id=my_offer_id,
        competitor_offer_ids=competitor_offer_ids,
        min_price=min_price,
        max_price=max_price,
        beat_amount=beat_amount,
        realtime_prices=realtime_prices,
        detailed=_detailed_log,
    )
    key = f"{url}|{my_offer_id}"
    return (key, rec, url)


def _do_woocommerce_update(product_id: int | None, new_price: float) -> str:
    """Handle WooCommerce update logic. Returns status string."""
    if not product_id:
        log.warning("[Step 6/6] No product_id; skip WooCommerce update")
        return "Skipped (no product_id)"

    prod = get_product(product_id)
    wc_price_str = (prod or {}).get("regular_price") or (prod or {}).get("price") or ""
    try:
        wc_price = float(wc_price_str)
        if abs(wc_price - new_price) < 0.005:
            log.info("[Step 6/6] [yellow]Skipped[/]: WooCommerce price $%.2f matches new price", new_price)
            return "Skipped (same price)"
        log.info("[Step 6/6] Updating WooCommerce product %s: $%.2f → $%.2f", product_id, wc_price, new_price)
    except (ValueError, TypeError):
        log.info("[Step 6/6] Updating WooCommerce product %s to $%.2f", product_id, new_price)

    resp = update_product_price(product_id, f"{new_price:.2f}")
    if not resp:
        alert_error(0, "WC_UPDATE_FAILED", f"Product {product_id}: failed to update to ${new_price:.2f}")
    return "Updated" if resp else "Error"


def run_once(
    csv_path: str,
    parallel: bool = False,
    max_workers: int = 3,
    update_woocommerce: bool = False,
) -> dict[str, tuple[float, str]] | None:
    """Read CSV, scrape AllKeyShop + competitor sites, run beat algorithm."""
    log.info("[Step 1/6] Validating CSV path: %s", csv_path)
    try:
        path = validate_csv_path(csv_path)
    except ValidationError as e:
        log.error("Invalid CSV path: %s", e)
        return None
    if not path.exists():
        log.error("CSV not found: %s", csv_path)
        return None

    with open(path, encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
        if not rows:
            log.warning("CSV is empty")
            return {}
        norm = {h.strip().lower(): h for h in rows[0].keys() if h is not None}

    # Map CSV columns
    url_col = norm.get(next((k for k in norm if "scrap" in k or ("url" in k and "comp" not in k)), "scrap_url"), "scrap_url")
    my_offer_col = norm.get(next((k for k in norm if "my" in k and "offer" in k), "my_offer_id"), "my_offer_id")
    comp_col = norm.get(next((k for k in norm if "competitor" in k and "offer" in k), "competitor_offer_ids"), "competitor_offer_ids")
    comp_urls_col = norm.get(next((k for k in norm if "competitor" in k and "url" in k), "competitor_urls"))
    min_col = norm.get(next((k for k in norm if "min" in k and ("price" in k or "limit" in k)), "min_price"))
    max_col = norm.get(next((k for k in norm if "max" in k and "price" in k), "max_price"))
    beat_col = norm.get(next((k for k in norm if "beat" in k), "beat_amount"))
    discount_col = norm.get(next((k for k in norm if "discount" in k), "discount"))
    prod_col = norm.get(next((k for k in norm if "product" in k and "id" in k), "product_id"))
    status_col = norm.get(next((k for k in norm if k == "status"), None))

    history = load_history(PRICE_HISTORY_FILE)

    log.info("[Step 2/6] Parsing %d row(s) from CSV", len(rows))
    tasks: list[tuple] = []
    skipped_disabled = 0
    skipped_watchdog = 0

    for i, row in enumerate(rows, start=2):
        row_status = _STATUS_ACTIVE
        if status_col:
            row_status = _normalize_status(row.get(status_col, "active"))
            if row_status == _STATUS_DISABLED:
                skipped_disabled += 1
                log.debug("Row %d: status=disabled — skipped", i)
                continue

        url_raw = row.get(url_col, "").strip()
        if not url_raw:
            continue
        try:
            url = validate_url(url_raw)
        except ValidationError:
            continue

        val = row.get(my_offer_col, "").strip()
        if not val or not val.isdigit():
            log.warning("Row %d: Missing or invalid my_offer_id; skip", i)
            continue
        my_offer_id = int(val)

        if row_status == _STATUS_WATCHDOG:
            history_key = f"{url}|{my_offer_id}"
            if not is_watchdog_check_due(history_key, history, WATCHDOG_INTERVAL):
                skipped_watchdog += 1
                stable_h = get_stable_hours(history_key, history)
                log.debug("Row %d: watchdog (stable %.1fh), next check not due — skipped", i, stable_h)
                continue
            stable_h = get_stable_hours(history_key, history)
            log.info("[Watchdog] Row %d: checking (stable %.1fh, interval %ds)", i, stable_h, WATCHDOG_INTERVAL)

        competitor_offer_ids: list[int] = []
        val = row.get(comp_col, "").strip()
        if val:
            competitor_offer_ids = parse_offer_ids(val)
        if not competitor_offer_ids:
            log.warning("Row %d: No competitor_offer_ids", i)

        # Competitor website URLs (optional, pipe-separated)
        competitor_urls: list[str] = []
        if comp_urls_col:
            val = row.get(comp_urls_col, "").strip()
            if val:
                competitor_urls = _parse_competitor_urls(val)

        min_price: float | None = None
        if min_col:
            val = row.get(min_col, "").strip()
            if val:
                try:
                    min_price = validate_price(float(val))
                except (ValueError, ValidationError):
                    pass

        max_price: float | None = None
        if max_col:
            val = row.get(max_col, "").strip()
            if val:
                try:
                    max_price = validate_price(float(val))
                except (ValueError, ValidationError):
                    pass

        beat_amount = 0.01
        if beat_col:
            val = row.get(beat_col, "").strip()
            if val:
                try:
                    beat_amount = validate_beat_amount(float(val))
                except (ValueError, ValidationError):
                    pass

        discount = 0.0
        if discount_col:
            val = row.get(discount_col, "").strip()
            if val:
                discount = validate_discount(float(val))

        product_id: int | None = None
        if prod_col:
            val = row.get(prod_col, "").strip()
            if val and val.isdigit():
                product_id = int(val)

        tasks.append((url, my_offer_id, competitor_offer_ids, min_price, max_price, beat_amount, discount, product_id, competitor_urls, i, row_status))

    if skipped_disabled:
        log.info("[Step 2/6] Skipped %d disabled row(s)", skipped_disabled)
    if skipped_watchdog:
        log.info("[Step 2/6] Skipped %d watchdog row(s) (not due yet)", skipped_watchdog)
    log.info("Processing %d row(s) from %s (parallel=%s, workers=%d)", len(tasks), csv_path, parallel, max_workers)

    # Pre-scrape unique URLs once (deduplication)
    unique_aks_urls = list({t[0] for t in tasks})
    unique_comp_urls = list({u for t in tasks for u in t[8]})
    offers_cache: dict[str, list] = {}
    comp_cache: dict[str, float | None] = {}

    if unique_aks_urls:
        log.info("[Step 2.5/6] Pre-scraping %d unique AllKeyShop URL(s)", len(unique_aks_urls))
        for url in unique_aks_urls:
            try:
                offers = scrape_allkeyshop(url)
                offers_cache[url] = offers if offers else []
            except ScrapeError as e:
                log.warning("Pre-scrape %s failed: %s — rows using this URL will skip", url[:50], e.kind.value)
                offers_cache[url] = []
            except Exception as e:
                log.warning("Pre-scrape %s failed: %s — rows using this URL will skip", url[:50], e)
                offers_cache[url] = []

    if unique_comp_urls:
        log.info("[Step 2.5/6] Pre-scraping %d unique competitor URL(s)", len(unique_comp_urls))
        scraped = scrape_competitor_prices(unique_comp_urls)
        comp_cache = {u: p for u, p in scraped}

    results: dict[str, tuple[float, str]] = {}
    summary_rows: list[tuple] = []
    _wc_updated = False
    status_updates: dict[int, str] = {}

    def _handle_result(
        key: str,
        rec: PriceRecommendation,
        url: str,
        discount: float,
        product_id: int | None,
        my_offer_id: int = 0,
        row_status: str = _STATUS_ACTIVE,
        row_idx: int = 0,
    ) -> None:
        new_price = _apply_discount(rec.new_price, discount)

        changed, old_price = detect_change(
            key, rec.competitor_price, 0,
            rec.competitor_merchant_name, rec.current_price, history,
        )
        if changed and old_price is not None:
            log.info(
                "[bold yellow]COMPETITOR CHANGED[/] %s: $%.2f → $%.2f",
                rec.competitor_merchant_name, old_price, rec.competitor_price,
            )
        update_history(
            key, rec.competitor_price, 0,
            rec.competitor_merchant_name, rec.current_price, history,
        )
        results[key] = (new_price, rec.reason)

        # Auto-switch: watchdog → active (price changed)
        if row_status == _STATUS_WATCHDOG and changed:
            log.info(
                "[bold green][Watchdog → Active][/] Row %d: competitor price changed, resuming active monitoring",
                row_idx,
            )
            status_updates[row_idx] = _STATUS_ACTIVE

        # Auto-switch: active → watchdog (stable long enough)
        if row_status == _STATUS_ACTIVE and should_switch_to_watchdog(key, history, WATCHDOG_THRESHOLD_HOURS):
            stable_h = get_stable_hours(key, history)
            log.info(
                "[bold yellow][Active → Watchdog][/] Row %d: competitor stable for %.1fh (threshold %.1fh), switching to watchdog",
                row_idx, stable_h, WATCHDOG_THRESHOLD_HOURS,
            )
            status_updates[row_idx] = _STATUS_WATCHDOG

        if discount > 0:
            log.info("[Step 5/6] New price: $%.2f (after %.0f%% discount → $%.2f) (current $%.2f)", new_price, discount, rec.new_price, rec.current_price)
        else:
            log.info("[Step 5/6] New price: $%.2f (current $%.2f) | %s", new_price, rec.current_price, rec.reason)

        wc_id_str = str(product_id) if product_id else "—"
        if update_woocommerce:
            wc_status = _do_woocommerce_update(product_id, new_price)
            if wc_status == "Updated":
                nonlocal _wc_updated
                _wc_updated = True
                if CRAWL_TRACKER_ENABLED and my_offer_id:
                    record_update(my_offer_id, rec.new_price)
        else:
            wc_status = "Dry run"

        summary_rows.append((wc_id_str, rec.current_price, rec.new_price, discount, new_price, rec.competitor_price, rec.competitor_source, rec.reason, wc_status))

    if parallel and len(tasks) > 1:
        log.info("[Step 3/6] Starting parallel scrape of %d URL(s)", len(tasks))

        def _run_task(task: tuple) -> tuple | None:
            url, moid, cids, minp, maxp, beat, disc, pid, curls, ridx, rstatus = task
            out = _process_row(url, moid, cids, minp, maxp, beat, disc, curls, ridx, offers_cache=offers_cache, comp_cache=comp_cache)
            if out:
                key, rec, u = out
                return (key, rec, u, disc, pid, moid, rstatus, ridx)
            return None

        with ThreadPoolExecutor(max_workers=max_workers) as ex:
            futures = {ex.submit(_run_task, t): t for t in tasks}
            for fut in as_completed(futures):
                out = fut.result()
                if not out:
                    continue
                key, rec, url, discount, product_id, moid, rstatus, ridx = out
                if not rec:
                    log.warning("[Step 5/6] No offer found for this row; skip")
                    continue
                _handle_result(key, rec, url, discount, product_id, my_offer_id=moid, row_status=rstatus, row_idx=ridx)
    else:
        for task in tasks:
            url, my_offer_id, comp_ids, min_price, max_price, beat_amount, discount, product_id, comp_urls, row_idx, row_status = task
            mode_label = f" [{row_status}]" if row_status != _STATUS_ACTIVE else ""
            log.info("[Step 3/6] Row %d%s: Scraping %s", row_idx, mode_label, url)
            out = _process_row(url, my_offer_id, comp_ids, min_price, max_price, beat_amount, discount, comp_urls, row_idx, offers_cache=offers_cache, comp_cache=comp_cache)
            if not out:
                continue
            key, rec, _ = out
            if not rec:
                log.warning("[Step 5/6] my_offer_id=%s not found on this page; skip", my_offer_id)
                continue
            _handle_result(key, rec, url, discount, product_id, my_offer_id=my_offer_id, row_status=row_status, row_idx=row_idx)

    save_history(history, PRICE_HISTORY_FILE)

    if status_updates:
        _update_csv_status(path, status_updates)
        for ridx, new_status in status_updates.items():
            log.info("[Status] Row %d → %s", ridx, new_status)

    if summary_rows and _detailed_log:
        log.info("")
        table = Table(title="Price Summary", show_header=True, header_style="bold cyan")
        table.add_column("Product ID", style="dim")
        table.add_column("Our Price", justify="right")
        table.add_column("Beat Price", justify="right")
        table.add_column("Discount %", justify="right")
        table.add_column("Update Price", justify="right", style="bold green")
        table.add_column("Competitor $", justify="right")
        table.add_column("Source", style="dim", max_width=25)
        table.add_column("Reason", style="dim", max_width=35)
        table.add_column("Status", justify="center", style="bold")
        for row in summary_rows:
            wc_id, old_p, beat_p, disc, update_p, comp_p, source, reason, status = row
            status_style = "green" if status == "Updated" else ("yellow" if "Skipped" in status else ("red" if status == "Error" else "dim"))
            table.add_row(
                wc_id,
                f"${old_p:.2f}",
                f"${beat_p:.2f}",
                f"{disc:.0f}%" if disc else "—",
                f"${update_p:.2f}",
                f"${comp_p:.2f}",
                (source[:22] + "...") if len(source) > 25 else source,
                (reason[:32] + "...") if len(reason) > 35 else reason,
                f"[{status_style}]{status}[/]",
            )
        Console().print(table)

    if _wc_updated:
        log.info("[Step 6b/6] WooCommerce price(s) updated — regenerating CTX Feed...")
        result = generate_feed("wf_feed_allkeyshopeuro")
        if result:
            log.info("[Step 6b/6] Feed regenerated: %s", result.get("feed_url", ""))
        else:
            log.warning("[Step 6b/6] Feed regeneration failed (check server logs)")

    if CRAWL_TRACKER_ENABLED:
        avg = get_avg_delay()
        if avg is not None:
            m, s = divmod(int(avg), 60)
            log.info("[Crawl Tracker] Average AllKeyShop crawl delay: %dm %ds", m, s)

    return results


def run(csv_path: str, parallel: bool = False, max_workers: int = 3, update_woocommerce: bool = False) -> None:
    """Single run."""
    run_once(csv_path, parallel=parallel, max_workers=max_workers, update_woocommerce=update_woocommerce)


def run_continuous(
    csv_path: str,
    interval: int,
    changes_only: bool = False,
    parallel: bool = False,
    max_workers: int = 3,
    update_woocommerce: bool = False,
) -> None:
    """Continuous check."""
    prev: dict[str, tuple[float, str]] = {}
    run_count = 0

    def _exit(signum: int, frame: object) -> None:
        log.info("Stopping continuous check (run %d)", run_count)
        raise SystemExit(0)

    signal.signal(signal.SIGINT, _exit)
    signal.signal(signal.SIGTERM, _exit)

    log.info("Continuous check (interval=%ds, parallel=%s). Ctrl+C to stop.", interval, parallel)

    while True:
        run_count += 1
        log.info("--- Run #%d ---", run_count)
        try:
            curr = run_once(csv_path, parallel=parallel, max_workers=max_workers, update_woocommerce=update_woocommerce) or {}
        except SystemExit:
            raise
        except Exception as e:
            log.exception("Run failed: %s", e)
            alert_error(0, "BOT_CRASH", str(e)[:300])
            curr = {}

        if changes_only and prev:
            for key, (price, reason) in curr.items():
                if key not in prev or prev[key][0] != price:
                    log.info("[bold yellow]PRICE CHANGED[/] %s → $%.2f | %s", key.split("|")[0][:50], price, reason)
        prev = curr

        log.info("Next check in %d seconds...", interval)
        time.sleep(interval)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Competitive beat: AllKeyShop + real-time competitor scraping",
    )
    parser.add_argument("csv", nargs="?", default="products.csv", help="Path to CSV file")
    parser.add_argument("-v", "--verbose", action="store_true", help="Enable debug logging")
    parser.add_argument("--continuous", "-c", action="store_true", help="Run continuously")
    parser.add_argument("--interval", "-i", type=int, default=CHECK_INTERVAL, help="Seconds between checks")
    parser.add_argument("--changes-only", action="store_true", help="In continuous mode, only log when price changes")
    parser.add_argument("--parallel", "-p", action="store_true", help="Scrape URLs in parallel")
    parser.add_argument("--workers", "-w", type=int, default=MAX_WORKERS, help="Max parallel workers (default: %(default)s)")
    parser.add_argument("--update", "-u", action="store_true", help="Enable WooCommerce auto-update")
    parser.add_argument("--no-update", action="store_true", help="Disable WooCommerce auto-update")
    parser.add_argument("--detail", "-d", action="store_true", help="Show detailed price analysis logs")
    args = parser.parse_args()

    global _detailed_log
    _detailed_log = args.detail

    if args.verbose:
        import logging
        log.setLevel(logging.DEBUG)

    if args.no_update:
        update_woocommerce = False
    elif args.update:
        update_woocommerce = True
    else:
        update_woocommerce = WC_AUTO_UPDATE

    workers = max(1, min(10, args.workers))
    if update_woocommerce:
        log.info("[WooCommerce] Auto-update enabled")
    else:
        log.info("[WooCommerce] Auto-update disabled")

    if args.continuous:
        run_continuous(
            args.csv,
            max(30, args.interval),
            changes_only=args.changes_only,
            parallel=args.parallel,
            max_workers=workers,
            update_woocommerce=update_woocommerce,
        )
    else:
        run(args.csv, parallel=args.parallel, max_workers=workers, update_woocommerce=update_woocommerce)


if __name__ == "__main__":
    main()
