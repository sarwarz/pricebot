"""
Price analyzer: competitive beat algorithm.
Compares AllKeyShop offer prices (after voucher discount) AND optional real-time
competitor website prices (applies voucher discount from AllKeyShop data).
Beats the LOWER (cheapest) price from either source to ensure #1 position.
"""
from dataclasses import dataclass

from scrapers.allkeyshop_scraper import Offer
from config import MERCHANT_ID
from logger import get_logger
from analysis.position_tracker import find_position, get_cheapest_by_offer_ids
from utils.validators import (
    ValidationError,
    validate_beat_amount,
    validate_price,
)

log = get_logger(__name__)


@dataclass
class PriceRecommendation:
    """Result: suggested new price to beat competitors."""

    new_price: float
    current_price: float
    competitor_price: float
    competitor_source: str
    competitor_merchant_name: str
    reason: str


def _apply_price_bounds(
    price: float,
    min_price: float | None,
    max_price: float | None,
) -> tuple[float, str]:
    """Apply min/max price bounds. Returns (final_price, reason_suffix)."""
    if max_price is not None and price > max_price:
        return (max_price, f" (capped at max ${max_price:.2f})")
    if min_price is not None and price < min_price:
        return (min_price, f" (min floor ${min_price:.2f})")
    return (price, "")


def _get_best_voucher_discount(offers: list[Offer], offer_ids: list[int]) -> tuple[float, str]:
    """
    Find the highest voucher discount among the given competitor offer IDs.
    Returns (discount_value, discount_type).
    """
    best_val = 0.0
    best_type = ""
    ids_set = set(offer_ids)
    for o in offers:
        if o.offer_id in ids_set and o.voucher_discount_value > best_val:
            best_val = o.voucher_discount_value
            best_type = o.voucher_discount_type
    return best_val, best_type


def _apply_voucher_discount(price: float, discount_value: float, discount_type: str) -> float:
    """Apply voucher discount to a price. Returns discounted price."""
    if discount_value <= 0:
        return price
    if discount_type == "%":
        return round(price * (1 - discount_value / 100), 2)
    return round(max(price - discount_value, 0.01), 2)


def analyze(
    offers: list[Offer],
    *,
    my_offer_id: int,
    competitor_offer_ids: list[int],
    min_price: float | None = None,
    max_price: float | None = None,
    beat_amount: float = 0.01,
    realtime_prices: list[tuple[str, float]] | None = None,
    detailed: bool = False,
) -> PriceRecommendation | None:
    """
    3-tier competitive beat algorithm: min_price ↔ beat zone ↔ max_price.

    1. Find our exact offer (by my_offer_id)
    2. Find cheapest competitor on AllKeyShop (by offer IDs) — already after voucher
    3. If realtime_prices given, apply voucher discount from AllKeyShop data
    4. Beat the LOWER of AllKeyShop vs real-time discounted price
    5. Apply bounds: cap at max_price, floor at min_price
    6. If no competitor found → use max_price (profit mode)

    Args:
        offers: Scraped AllKeyShop offers (sorted by price).
        my_offer_id: Your AllKeyShop offer ID (exact match).
        competitor_offer_ids: AllKeyShop offer IDs to beat.
        min_price: Minimum price floor (never go below).
        max_price: Maximum/default price (use when no competition or beat > max).
        beat_amount: Amount to undercut competitor by.
        realtime_prices: Optional list of (url, raw_price) from competitor websites.
    """
    try:
        min_price = validate_price(min_price)
        beat_amount = validate_beat_amount(beat_amount)
    except ValidationError as e:
        raise ValueError(f"Invalid input: {e}") from e

    if not offers:
        return None

    my_offer = find_position(offers, offer_id=my_offer_id)
    if not my_offer:
        log.warning("[Analyzer] my_offer_id=%d not found in AllKeyShop data", my_offer_id)
        return None

    if MERCHANT_ID and my_offer.offer.merchant_id != MERCHANT_ID:
        log.error(
            "[SAFETY] offer %d belongs to %s (merchant %d), NOT your merchant %d — skipped!",
            my_offer_id, my_offer.offer.merchant_name,
            my_offer.offer.merchant_id, MERCHANT_ID,
        )
        return None

    # ── AllKeyShop Analysis ──────────────────────────────────────────
    if detailed:
        log.info("[bold cyan]── AllKeyShop Analysis ──[/]")
        log.info(
            "  Your offer: %s #%d @ $%.2f (position #%d of %d)",
            my_offer.offer.merchant_name, my_offer.offer.offer_id,
            my_offer.offer.price, my_offer.position, len(offers),
        )

    aks_price: float | None = None
    aks_name = ""
    aks_source = ""
    if competitor_offer_ids:
        competitor_po = get_cheapest_by_offer_ids(offers, competitor_offer_ids)
        if competitor_po:
            aks_price = competitor_po.offer.price
            aks_name = competitor_po.offer.merchant_name
            aks_source = f"AllKeyShop offer={competitor_po.offer.offer_id}"
            if detailed:
                log.info(
                    "  Competitor: %s #%d @ $%.2f (position #%d)",
                    aks_name, competitor_po.offer.offer_id,
                    aks_price, competitor_po.position,
                )
                if competitor_po.offer.voucher_code:
                    log.info(
                        "  Voucher: %s (%.0f%s off → original $%.2f)",
                        competitor_po.offer.voucher_code,
                        competitor_po.offer.voucher_discount_value,
                        "%" if competitor_po.offer.voucher_discount_type == "%" else " flat",
                        competitor_po.offer.original_price,
                    )
                aks_beat = round(aks_price - beat_amount, 2)
                log.info("  AKS beat price: $%.2f (undercut by $%.2f)", aks_beat, beat_amount)
        else:
            if detailed:
                log.warning("  No matching competitor offers found on AllKeyShop")

    # ── Real-time Analysis ───────────────────────────────────────────
    rt_price: float | None = None
    rt_url = ""
    if realtime_prices:
        if detailed:
            log.info("[bold cyan]── Real-time Analysis ──[/]")
        discount_val, discount_type = _get_best_voucher_discount(offers, competitor_offer_ids)
        if detailed and discount_val > 0:
            log.info(
                "  Voucher discount applied: %.0f%s",
                discount_val, "%" if discount_type == "%" else " flat",
            )
        for url, raw_price in realtime_prices:
            if raw_price <= 0:
                continue
            if discount_val > 0:
                discounted = _apply_voucher_discount(raw_price, discount_val, discount_type)
                if detailed:
                    log.info(
                        "  %s: raw $%.2f → $%.2f (after %.0f%s voucher)",
                        _domain(url), raw_price, discounted, discount_val,
                        "%" if discount_type == "%" else " flat",
                    )
            else:
                discounted = raw_price
                if detailed:
                    log.info("  %s: $%.2f (no voucher to apply)", _domain(url), raw_price)
            if rt_price is None or discounted < rt_price:
                rt_price = discounted
                rt_url = url
        if detailed:
            if rt_price is not None:
                rt_beat = round(rt_price - beat_amount, 2)
                log.info("  RT cheapest: $%.2f from %s", rt_price, _domain(rt_url))
                log.info("  RT beat price: $%.2f (undercut by $%.2f)", rt_beat, beat_amount)
            else:
                log.warning("  No valid real-time prices found")

    # ── Combined Decision ────────────────────────────────────────────
    comp_price: float | None = None
    comp_name = ""
    comp_source = ""

    if aks_price is not None and rt_price is not None:
        if rt_price <= aks_price:
            comp_price = rt_price
            comp_name = _domain(rt_url)
            comp_source = f"Real-time ({comp_name})"
            winner = "Real-time" if rt_price < aks_price else "Tie → Real-time"
        else:
            comp_price = aks_price
            comp_name = aks_name
            comp_source = aks_source
            winner = "AllKeyShop"
        if detailed:
            log.info("[bold cyan]── Combined Decision ──[/]")
            log.info("  AllKeyShop: $%.2f (%s)", aks_price, aks_name)
            log.info("  Real-time:  $%.2f (%s)", rt_price, _domain(rt_url))
            log.info("  [bold yellow]Winner: %s @ $%.2f[/]", winner, comp_price)
    elif aks_price is not None:
        comp_price = aks_price
        comp_name = aks_name
        comp_source = aks_source
        if detailed:
            log.info("[bold cyan]── Combined Decision ──[/]")
            log.info("  AllKeyShop only: $%.2f (%s)", aks_price, aks_name)
    elif rt_price is not None:
        comp_price = rt_price
        comp_name = _domain(rt_url)
        comp_source = f"Real-time ({comp_name})"
        if detailed:
            log.info("[bold cyan]── Combined Decision ──[/]")
            log.info("  Real-time only: $%.2f (%s)", rt_price, _domain(rt_url))

    if comp_price is None:
        fallback = max_price if max_price else my_offer.offer.price
        if max_price:
            log.info("[Analyzer] #%d: no competitor → reset to max_price $%.2f", my_offer_id, fallback)
        else:
            log.info("[Analyzer] #%d: no competitor → keep $%.2f", my_offer_id, fallback)
        return PriceRecommendation(
            new_price=fallback,
            current_price=my_offer.offer.price,
            competitor_price=0.0,
            competitor_source="",
            competitor_merchant_name="",
            reason=f"No competitor found; {'max_price' if max_price else 'keep current'}",
        )

    raw_new = round(comp_price - beat_amount, 2)
    if raw_new <= 0:
        raw_new = 0.01

    new_price, bounds_suffix = _apply_price_bounds(raw_new, min_price, max_price)

    # ── Final Result ─────────────────────────────────────────────────
    if my_offer.offer.price == new_price:
        reason = f"Already at target ${new_price:.2f} vs {comp_name} @ ${comp_price:.2f}{bounds_suffix}"
        if detailed:
            log.info("[bold green]── Final: NO CHANGE ──[/]")
            log.info("  Your price $%.2f = target $%.2f → no update needed", my_offer.offer.price, new_price)
        else:
            log.info("[Analyzer] #%d: $%.2f already at target → no change", my_offer_id, my_offer.offer.price)
        return PriceRecommendation(
            new_price=my_offer.offer.price,
            current_price=my_offer.offer.price,
            competitor_price=comp_price,
            competitor_source=comp_source,
            competitor_merchant_name=comp_name,
            reason=reason,
        )

    reason = f"Beat {comp_name} @ ${comp_price:.2f} [{comp_source}]{bounds_suffix}"
    direction = "↑" if new_price > my_offer.offer.price else "↓"
    if detailed:
        log.info("[bold green]── Final: NEW PRICE %s ──[/]", direction)
        log.info(
            "  Competitor: $%.2f (%s) → beat by $%.2f → new price: $%.2f%s",
            comp_price, comp_name, beat_amount, new_price, bounds_suffix,
        )
    else:
        log.info(
            "[Analyzer] #%d: $%.2f %s $%.2f (beat %s @ $%.2f via %s)%s",
            my_offer_id, my_offer.offer.price, direction, new_price,
            comp_name, comp_price, comp_source, bounds_suffix,
        )
    return PriceRecommendation(
        new_price=new_price,
        current_price=my_offer.offer.price,
        competitor_price=comp_price,
        competitor_source=comp_source,
        competitor_merchant_name=comp_name,
        reason=reason,
    )


def _domain(url: str) -> str:
    """Extract short domain from URL for display."""
    from urllib.parse import urlparse
    try:
        host = urlparse(url).netloc
        return host.removeprefix("www.")
    except Exception:
        return url[:30]
