"""
Position tracker: computes offer rank by price and looks up offers by offer ID.
Position 1 = lowest price; ties share the same position.
"""
from dataclasses import dataclass

from scrapers.allkeyshop_scraper import Offer


@dataclass
class PositionedOffer:
    """Offer with its price position (1 = cheapest)."""

    offer: Offer
    position: int


def compute_positions(offers: list[Offer]) -> list[PositionedOffer]:
    """
    Assign position (1-based rank) to each offer. Sorted by price ascending.
    Same price = same position.
    """
    if not offers:
        return []

    sorted_offers = sorted(offers, key=lambda o: o.price)
    result: list[PositionedOffer] = []
    pos = 1
    prev_price = None

    for o in sorted_offers:
        if prev_price is not None and o.price > prev_price:
            pos = len(result) + 1
        result.append(PositionedOffer(offer=o, position=pos))
        prev_price = o.price

    return result


def find_position(
    offers: list[Offer],
    *,
    offer_id: int,
) -> PositionedOffer | None:
    """Find position for an offer by its exact offer ID."""
    positioned = compute_positions(offers)
    for po in positioned:
        if po.offer.offer_id == offer_id:
            return po
    return None


def get_cheapest_by_offer_ids(
    offers: list[Offer],
    offer_ids: list[int],
) -> PositionedOffer | None:
    """Return the cheapest offer among the given offer IDs."""
    positioned = compute_positions(offers)
    ids_set = set(offer_ids)
    for po in positioned:
        if po.offer.offer_id in ids_set:
            return po
    return None
