#!/usr/bin/env python3
"""
Product CSV Manager — CLI tool to add, edit, delete, list, and validate products.

Usage:
    python products_cli.py list
    python products_cli.py add
    python products_cli.py edit <row>
    python products_cli.py delete <row>
    python products_cli.py validate
    python products_cli.py show <row>
"""
import csv
import shutil
import sys
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Confirm, FloatPrompt, IntPrompt, Prompt
from rich.table import Table

from utils.validators import (
    MAX_OFFER_ID,
    ValidationError,
    parse_offer_ids,
    validate_beat_amount,
    validate_discount,
    validate_price,
    validate_url,
)

console = Console()

CSV_PATH = Path(__file__).parent / "products.csv"
BACKUP_PATH = CSV_PATH.with_suffix(".csv.bak")

COLUMNS = [
    "my_offer_id",
    "competitor_offer_ids",
    "scrap_url",
    "min_price",
    "max_price",
    "beat_amount",
    "discount",
    "product_id",
    "competitor_urls",
    "status",
]


def _read_csv() -> list[dict]:
    if not CSV_PATH.exists():
        return []
    with open(CSV_PATH, encoding="utf-8") as f:
        reader = csv.DictReader(f)
        return list(reader)


def _write_csv(rows: list[dict]) -> None:
    shutil.copy2(CSV_PATH, BACKUP_PATH)
    with open(CSV_PATH, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def _validate_offer_id(val: str) -> int:
    val = val.strip()
    if not val.isdigit():
        raise ValidationError("Must be a numeric ID")
    n = int(val)
    if n < 1 or n > MAX_OFFER_ID:
        raise ValidationError(f"Offer ID must be between 1 and {MAX_OFFER_ID}")
    return n


def _prompt_field(label: str, current: str = "", required: bool = True) -> str:
    suffix = f" [{current}]" if current else ""
    while True:
        val = Prompt.ask(f"  {label}{suffix}") or current
        if val or not required:
            return val
        console.print("  [red]This field is required[/]")


def _prompt_product(existing: dict | None = None) -> dict:
    """Guided prompts for product fields with validation."""
    e = existing or {}
    row: dict = {}

    console.print()

    # AllKeyShop URL
    while True:
        val = _prompt_field("AllKeyShop URL", e.get("scrap_url", ""))
        try:
            validate_url(val)
            row["scrap_url"] = val
            break
        except ValidationError as err:
            console.print(f"  [red]{err}[/]")

    # My Offer ID
    while True:
        val = _prompt_field("My Offer ID", e.get("my_offer_id", ""))
        try:
            _validate_offer_id(val)
            row["my_offer_id"] = val
            break
        except ValidationError as err:
            console.print(f"  [red]{err}[/]")

    # Competitor Offer IDs
    while True:
        val = _prompt_field("Competitor Offer IDs (comma-separated)", e.get("competitor_offer_ids", ""))
        ids = parse_offer_ids(val)
        if ids:
            row["competitor_offer_ids"] = ",".join(str(i) for i in ids)
            break
        console.print("  [red]Enter at least one valid offer ID[/]")

    # Min Price
    while True:
        val = _prompt_field("Min Price", e.get("min_price", ""), required=False)
        if not val:
            row["min_price"] = ""
            break
        try:
            p = validate_price(float(val))
            row["min_price"] = str(p) if p is not None else ""
            break
        except (ValueError, ValidationError) as err:
            console.print(f"  [red]{err}[/]")

    # Max Price
    while True:
        val = _prompt_field("Max Price", e.get("max_price", ""), required=False)
        if not val:
            row["max_price"] = ""
            break
        try:
            p = validate_price(float(val))
            row["max_price"] = str(p) if p is not None else ""
            break
        except (ValueError, ValidationError) as err:
            console.print(f"  [red]{err}[/]")

    # Beat Amount
    while True:
        default = e.get("beat_amount", "0.01")
        val = _prompt_field("Beat Amount", default)
        try:
            b = validate_beat_amount(float(val))
            row["beat_amount"] = str(b)
            break
        except (ValueError, ValidationError) as err:
            console.print(f"  [red]{err}[/]")

    # Discount
    while True:
        default = e.get("discount", "0")
        val = _prompt_field("Discount %", default, required=False)
        if not val:
            row["discount"] = "0"
            break
        try:
            d = validate_discount(float(val))
            row["discount"] = str(d)
            break
        except (ValueError, ValidationError):
            console.print("  [red]Discount must be 0-99[/]")

    # WooCommerce Product ID
    while True:
        val = _prompt_field("WooCommerce Product ID", e.get("product_id", ""), required=False)
        if not val:
            row["product_id"] = ""
            break
        if val.isdigit():
            row["product_id"] = val
            break
        console.print("  [red]Must be a numeric ID[/]")

    # Competitor URLs
    val = _prompt_field("Competitor URLs (pipe | separated)", e.get("competitor_urls", ""), required=False)
    urls = []
    if val:
        for part in val.replace(",", "|").split("|"):
            u = part.strip()
            if u:
                try:
                    validate_url(u)
                    urls.append(u)
                except ValidationError:
                    console.print(f"  [yellow]Skipping invalid URL: {u[:60]}[/]")
    row["competitor_urls"] = "|".join(urls)

    # Status (active/watchdog/disabled)
    default_status = e.get("status", "active").strip().lower()
    if default_status in ("true", "1", "yes", "on", ""):
        default_status = "active"
    elif default_status in ("false", "0", "no", "off"):
        default_status = "disabled"
    if default_status not in ("active", "watchdog", "disabled"):
        default_status = "active"
    val = _prompt_field("Status (active/watchdog/disabled)", default_status)
    val = val.strip().lower()
    if val in ("active", "true", "1", "yes", "on"):
        row["status"] = "active"
    elif val == "watchdog":
        row["status"] = "watchdog"
    else:
        row["status"] = "disabled"

    return row


def _print_product_detail(idx: int, row: dict) -> None:
    """Print a single product in detail."""
    table = Table(show_header=False, box=None, padding=(0, 2))
    table.add_column("Field", style="bold cyan", width=22)
    table.add_column("Value")

    table.add_row("Row", str(idx))
    table.add_row("My Offer ID", row.get("my_offer_id", ""))
    table.add_row("Competitor IDs", row.get("competitor_offer_ids", ""))
    table.add_row("AllKeyShop URL", row.get("scrap_url", ""))
    table.add_row("Min Price", f"${row['min_price']}" if row.get("min_price") else "—")
    table.add_row("Max Price", f"${row['max_price']}" if row.get("max_price") else "—")
    table.add_row("Beat Amount", f"${row['beat_amount']}" if row.get("beat_amount") else "—")
    table.add_row("Discount", f"{row['discount']}%" if row.get("discount") and row["discount"] != "0" else "—")
    table.add_row("WC Product ID", row.get("product_id", "") or "—")
    comp_urls = row.get("competitor_urls", "")
    if comp_urls:
        for i, u in enumerate(comp_urls.split("|"), 1):
            table.add_row(f"Competitor URL #{i}", u)
    else:
        table.add_row("Competitor URLs", "—")

    status_val = row.get("status", "active").strip().lower()
    if status_val in ("active", "true", "1", "yes", "on", ""):
        status_display = "[green]Active[/]"
    elif status_val == "watchdog":
        status_display = "[yellow]Watchdog[/] (reduced frequency)"
    else:
        status_display = "[red]Disabled[/]"
    table.add_row("Status", status_display)

    console.print(Panel(table, title=f"Product Row {idx}", border_style="cyan"))


def cmd_list() -> None:
    rows = _read_csv()
    if not rows:
        console.print("[yellow]No products found in products.csv[/]")
        return

    table = Table(title="Products", show_header=True, header_style="bold cyan")
    table.add_column("Row", style="dim", justify="center", width=4)
    table.add_column("Offer ID", width=12)
    table.add_column("Competitor", width=12)
    table.add_column("AllKeyShop URL", max_width=40)
    table.add_column("Min $", justify="right", width=6)
    table.add_column("Max $", justify="right", width=6)
    table.add_column("Beat", justify="right", width=5)
    table.add_column("Disc", justify="right", width=5)
    table.add_column("WC ID", width=6)
    table.add_column("Competitor URLs", max_width=30)
    table.add_column("Status", justify="center", width=8)

    for i, row in enumerate(rows, 1):
        url = row.get("scrap_url", "")
        short_url = ("..." + url[-37:]) if len(url) > 40 else url
        comp_urls = row.get("competitor_urls", "")
        short_comp = ("..." + comp_urls[-27:]) if len(comp_urls) > 30 else comp_urls

        status_val = row.get("status", "active").strip().lower()
        if status_val in ("active", "true", "1", "yes", "on", ""):
            status_display = "[green]ON[/]"
        elif status_val == "watchdog":
            status_display = "[yellow]WD[/]"
        else:
            status_display = "[red]OFF[/]"

        table.add_row(
            str(i),
            row.get("my_offer_id", ""),
            row.get("competitor_offer_ids", ""),
            short_url,
            row.get("min_price", "") or "—",
            row.get("max_price", "") or "—",
            row.get("beat_amount", "") or "—",
            f"{row['discount']}%" if row.get("discount") and row["discount"] != "0" else "—",
            row.get("product_id", "") or "—",
            short_comp or "—",
            status_display,
        )

    console.print(table)
    console.print(f"\n  Total: {len(rows)} product(s)")


def cmd_show(row_num: int) -> None:
    rows = _read_csv()
    if row_num < 1 or row_num > len(rows):
        console.print(f"[red]Invalid row {row_num}. Valid: 1-{len(rows)}[/]")
        return
    _print_product_detail(row_num, rows[row_num - 1])


def cmd_add() -> None:
    console.print(Panel("Add New Product", style="bold green"))
    row = _prompt_product()

    rows = _read_csv()
    rows.append(row)
    _write_csv(rows)

    console.print(f"\n[green]Product added successfully (row {len(rows)})[/]")
    _print_product_detail(len(rows), row)


def cmd_edit(row_num: int) -> None:
    rows = _read_csv()
    if row_num < 1 or row_num > len(rows):
        console.print(f"[red]Invalid row {row_num}. Valid: 1-{len(rows)}[/]")
        return

    existing = rows[row_num - 1]
    console.print(Panel(f"Edit Product Row {row_num}", style="bold yellow"))
    console.print("  [dim]Press Enter to keep current value[/]\n")
    _print_product_detail(row_num, existing)

    updated = _prompt_product(existing)
    rows[row_num - 1] = updated
    _write_csv(rows)

    console.print(f"\n[green]Product row {row_num} updated successfully[/]")
    _print_product_detail(row_num, updated)


def cmd_delete(row_num: int) -> None:
    rows = _read_csv()
    if row_num < 1 or row_num > len(rows):
        console.print(f"[red]Invalid row {row_num}. Valid: 1-{len(rows)}[/]")
        return

    _print_product_detail(row_num, rows[row_num - 1])

    if not Confirm.ask(f"\n  Delete product row {row_num}?", default=False):
        console.print("[dim]Cancelled[/]")
        return

    removed = rows.pop(row_num - 1)
    _write_csv(rows)
    console.print(f"[green]Product row {row_num} deleted. Backup saved to {BACKUP_PATH.name}[/]")


def cmd_validate() -> None:
    rows = _read_csv()
    if not rows:
        console.print("[yellow]No products found[/]")
        return

    console.print(Panel("Validating products.csv", style="bold cyan"))
    errors: list[tuple[int, str]] = []
    warnings: list[tuple[int, str]] = []

    for i, row in enumerate(rows, 1):
        # Check column count
        if len(row) != len(COLUMNS):
            errors.append((i, f"Expected {len(COLUMNS)} columns, found {len(row)}"))

        # Offer ID
        oid = row.get("my_offer_id", "").strip()
        if not oid or not oid.isdigit():
            errors.append((i, f"Invalid my_offer_id: '{oid}'"))

        # Competitor IDs
        cids = row.get("competitor_offer_ids", "").strip()
        if not cids or not parse_offer_ids(cids):
            errors.append((i, f"Invalid competitor_offer_ids: '{cids}'"))

        # URL
        url = row.get("scrap_url", "").strip()
        if not url:
            errors.append((i, "Missing scrap_url"))
        else:
            try:
                validate_url(url)
            except ValidationError as e:
                errors.append((i, f"Invalid scrap_url: {e}"))

        # Prices
        for field in ("min_price", "max_price"):
            val = row.get(field, "").strip()
            if val:
                try:
                    validate_price(float(val))
                except (ValueError, ValidationError) as e:
                    errors.append((i, f"Invalid {field} '{val}': {e}"))

        minp = row.get("min_price", "").strip()
        maxp = row.get("max_price", "").strip()
        if minp and maxp:
            try:
                if float(minp) > float(maxp):
                    errors.append((i, f"min_price ({minp}) > max_price ({maxp})"))
            except ValueError:
                pass

        # Beat amount
        beat = row.get("beat_amount", "").strip()
        if not beat:
            errors.append((i, "Missing beat_amount"))
        else:
            try:
                validate_beat_amount(float(beat))
            except (ValueError, ValidationError) as e:
                errors.append((i, f"Invalid beat_amount '{beat}': {e}"))

        # Discount
        disc = row.get("discount", "").strip()
        if disc:
            try:
                d = float(disc)
                if d < 0 or d >= 100:
                    warnings.append((i, f"Discount {d}% out of range (0-99)"))
            except ValueError:
                errors.append((i, f"Invalid discount '{disc}'"))

        # Product ID
        pid = row.get("product_id", "").strip()
        if not pid:
            warnings.append((i, "No WooCommerce product_id"))
        elif not pid.isdigit():
            errors.append((i, f"Invalid product_id '{pid}' (must be numeric)"))

        # Status
        status = row.get("status", "").strip().lower()
        if status and status not in ("active", "watchdog", "disabled", "true", "false", "1", "0", "yes", "no", "on", "off"):
            warnings.append((i, f"Unexpected status value: '{status}' (use active/watchdog/disabled)"))

        # Competitor URLs
        comp = row.get("competitor_urls", "").strip()
        if comp:
            for u in comp.split("|"):
                u = u.strip()
                if u:
                    try:
                        validate_url(u)
                    except ValidationError:
                        warnings.append((i, f"Invalid competitor URL: {u[:50]}"))

    if errors:
        console.print(f"\n[red bold]ERRORS ({len(errors)}):[/]")
        for row_num, msg in errors:
            console.print(f"  Row {row_num}: [red]{msg}[/]")

    if warnings:
        console.print(f"\n[yellow bold]WARNINGS ({len(warnings)}):[/]")
        for row_num, msg in warnings:
            console.print(f"  Row {row_num}: [yellow]{msg}[/]")

    if not errors and not warnings:
        console.print(f"\n[green bold]All {len(rows)} product(s) are valid[/]")
    elif not errors:
        console.print(f"\n[green]No errors found ({len(warnings)} warning(s))[/]")
    else:
        console.print(f"\n[red]Found {len(errors)} error(s), {len(warnings)} warning(s)[/]")


def main() -> None:
    if len(sys.argv) < 2:
        console.print(Panel.fit(
            "[bold]Product CSV Manager[/]\n\n"
            "  [cyan]list[/]              Show all products\n"
            "  [cyan]show[/] <row>        Show product details\n"
            "  [cyan]add[/]               Add new product\n"
            "  [cyan]edit[/] <row>        Edit a product\n"
            "  [cyan]delete[/] <row>      Delete a product\n"
            "  [cyan]validate[/]          Check CSV for errors\n\n"
            "  Example: [dim]python products_cli.py add[/]",
            title="Usage",
            border_style="cyan",
        ))
        return

    cmd = sys.argv[1].lower()

    if cmd == "list" or cmd == "ls":
        cmd_list()
    elif cmd == "show" or cmd == "view":
        if len(sys.argv) < 3:
            console.print("[red]Usage: python products_cli.py show <row_number>[/]")
            return
        try:
            cmd_show(int(sys.argv[2]))
        except ValueError:
            console.print("[red]Row must be a number[/]")
    elif cmd == "add" or cmd == "new":
        cmd_add()
    elif cmd == "edit" or cmd == "update":
        if len(sys.argv) < 3:
            console.print("[red]Usage: python products_cli.py edit <row_number>[/]")
            return
        try:
            cmd_edit(int(sys.argv[2]))
        except ValueError:
            console.print("[red]Row must be a number[/]")
    elif cmd in ("delete", "del", "remove", "rm"):
        if len(sys.argv) < 3:
            console.print("[red]Usage: python products_cli.py delete <row_number>[/]")
            return
        try:
            cmd_delete(int(sys.argv[2]))
        except ValueError:
            console.print("[red]Row must be a number[/]")
    elif cmd in ("validate", "check"):
        cmd_validate()
    else:
        console.print(f"[red]Unknown command: {cmd}[/]")
        console.print("Run [cyan]python products_cli.py[/] for help")


if __name__ == "__main__":
    main()
