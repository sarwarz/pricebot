#!/usr/bin/env python3
"""
Standalone WooCommerce product price checker.
Fetches current prices from your store via REST API.

Usage:
    python woocommerce_scraper.py products.csv       # products from CSV
    python woocommerce_scraper.py --all               # all products (paginated)
    python woocommerce_scraper.py --id 9299           # single product by ID
    python woocommerce_scraper.py --sku "OFFICE-2021"  # single product by SKU
"""
import argparse
import csv
import sys

from rich.console import Console
from rich.table import Table

from logger import get_logger
from integrations.woocommerce_api import get_client, get_product, get_product_by_sku

log = get_logger(__name__)


def _format_price(val: str | None) -> str:
    if not val:
        return "—"
    try:
        return f"${float(val):.2f}"
    except (ValueError, TypeError):
        return val


def _product_row(p: dict) -> tuple[str, str, str, str, str, str]:
    """Extract display fields from a WooCommerce product dict."""
    pid = str(p.get("id", ""))
    name = (p.get("name") or "")[:40]
    sku = p.get("sku") or "—"
    regular = _format_price(p.get("regular_price"))
    sale = _format_price(p.get("sale_price"))
    current = _format_price(p.get("price"))
    return (pid, name, sku, regular, sale, current)


def fetch_by_csv(csv_path: str) -> list[dict]:
    """Read product IDs from CSV and fetch each from WooCommerce."""
    products = []
    with open(csv_path, encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = list(reader)

    norm = {h.strip().lower(): h for h in rows[0].keys() if h is not None}
    prod_col = norm.get(next((k for k in norm if "product" in k and "id" in k), "product_id"))
    if not prod_col:
        log.error("No product_id column found in CSV")
        return []

    seen = set()
    for row in rows:
        val = row.get(prod_col, "").strip()
        if not val or not val.isdigit() or val in seen:
            continue
        seen.add(val)
        product = get_product(int(val))
        if product:
            products.append(product)
        else:
            log.warning("Product %s not found", val)
    return products


def fetch_all() -> list[dict]:
    """Fetch all products from WooCommerce (paginated)."""
    wc = get_client()
    products = []
    page = 1
    while True:
        try:
            resp = wc.get("products", params={"per_page": 100, "page": page})
            if resp.status_code != 200:
                break
            batch = resp.json()
            if not batch:
                break
            products.extend(batch)
            page += 1
        except Exception as e:
            log.error("Error fetching page %d: %s", page, e)
            break
    return products


def display_table(products: list[dict], title: str = "WooCommerce Products") -> None:
    """Print a rich table of products."""
    if not products:
        log.warning("No products to display")
        return

    table = Table(title=title, show_header=True, header_style="bold cyan")
    table.add_column("ID", style="dim")
    table.add_column("Name", max_width=40)
    table.add_column("SKU", style="dim")
    table.add_column("Regular", justify="right")
    table.add_column("Sale", justify="right")
    table.add_column("Current", justify="right", style="bold green")

    for p in products:
        table.add_row(*_product_row(p))

    Console().print(table)
    log.info("Total: %d product(s)", len(products))


def main() -> None:
    parser = argparse.ArgumentParser(description="WooCommerce product price checker")
    parser.add_argument("csv", nargs="?", help="CSV file with product_id column")
    parser.add_argument("--all", action="store_true", help="Fetch all products")
    parser.add_argument("--id", type=int, help="Fetch single product by ID")
    parser.add_argument("--sku", type=str, help="Fetch single product by SKU")
    args = parser.parse_args()

    if args.id:
        product = get_product(args.id)
        if product:
            display_table([product], title=f"Product #{args.id}")
        else:
            log.error("Product %d not found", args.id)
    elif args.sku:
        product = get_product_by_sku(args.sku)
        if product:
            display_table([product], title=f"Product SKU: {args.sku}")
        else:
            log.error("Product with SKU '%s' not found", args.sku)
    elif args.all:
        log.info("Fetching all products from WooCommerce...")
        products = fetch_all()
        display_table(products, title="All WooCommerce Products")
    elif args.csv:
        log.info("Reading product IDs from %s", args.csv)
        products = fetch_by_csv(args.csv)
        display_table(products, title=f"Products from {args.csv}")
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
