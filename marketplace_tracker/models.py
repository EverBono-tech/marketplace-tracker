"""Data models and shared constants for Marketplace Tracker."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

VALID_STATUSES = (
    "new",
    "watching",
    "considering",
    "passed",
    "sold",
    "archived",
)

VALID_DATA_KINDS = ("observed", "synthetic")

VALID_RADIUS_UNITS = ("mi", "km")

MANUAL_ONLY_SOURCES = frozenset({"facebook-marketplace"})

# Fields that are intentionally rejected/ignored to avoid collecting PII or GPS coordinates.
DISALLOWED_PII_FIELDS = frozenset(
    {
        "seller",
        "seller_name",
        "owner",
        "poster",
        "author",
        "contact",
        "contact_info",
        "phone",
        "phone_number",
        "mobile",
        "tel",
        "email",
        "email_address",
        "address",
        "street",
        "street_address",
        "exact_address",
        "exact_location",
        "coordinates",
        "coords",
        "lat",
        "lon",
        "lng",
        "latitude",
        "longitude",
    }
)


@dataclass
class ListingInput:
    """Normalized incoming listing ready for persistence."""

    title: str
    source: Optional[str] = None
    url: Optional[str] = None
    canonical_url: Optional[str] = None
    price_cents: Optional[int] = None
    currency: Optional[str] = None
    coarse_area: Optional[str] = None
    listed_at: Optional[str] = None
    seen_at: str = ""
    status: str = "new"
    favorite: bool = False
    notes: str = ""
    origin: str = "manual"
    data_kind: str = "observed"
    distance_value: Optional[float] = None
    distance_unit: Optional[str] = None
    delivery_option: Optional[str] = None
    watchlist_id: Optional[int] = None
    captured_at: Optional[str] = None
    warnings: list[str] = field(default_factory=list)


@dataclass
class ImportSummary:
    """Outcome counters and messages for a batch import."""

    inserted: int = 0
    updated: int = 0
    duplicates: int = 0
    price_changes: int = 0
    skipped: int = 0
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    listing_ids: list[int] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return {
            "inserted": self.inserted,
            "updated": self.updated,
            "duplicates": self.duplicates,
            "price_changes": self.price_changes,
            "skipped": self.skipped,
            "warnings": self.warnings,
            "errors": self.errors,
            "listing_ids": self.listing_ids,
        }


def format_price(price_cents: Optional[int], currency: Optional[str]) -> str:
    """Format an integer minor-unit price without inventing missing currency."""
    if price_cents is None:
        return "unknown price"
    if price_cents == 0:
        return "Free" if not currency else f"Free ({currency})"
    if price_cents % 100 == 0:
        amount = f"{price_cents // 100:,}"
    else:
        amount = f"{price_cents / 100:,.2f}"
    if currency:
        return f"{amount} {currency}"
    return f"{amount} (currency unknown)"


def compute_unknowns(row: dict[str, object]) -> list[str]:
    """Return clear labels for missing key fields on a listing record."""
    unknowns: list[str] = []
    if row.get("price_cents") is None:
        unknowns.append("price")
    elif not row.get("currency") and row.get("price_cents") != 0:
        unknowns.append("currency")
    if not row.get("canonical_url"):
        unknowns.append("source link")
    if not row.get("source"):
        unknowns.append("source")
    if not row.get("coarse_area"):
        unknowns.append("coarse area")
    if not row.get("listed_at"):
        unknowns.append("listing date")
    if row.get("distance_value") is None:
        unknowns.append("distance")
    return unknowns


def convert_distance(value: float, from_unit: str, to_unit: str) -> float:
    """Convert distance exactly between miles and kilometers."""
    fu = from_unit.lower()
    tu = to_unit.lower()
    if fu == tu:
        return value
    if fu == "mi" and tu == "km":
        return value * 1.609344
    if fu == "km" and tu == "mi":
        return value / 1.609344
    raise ValueError(f"Unsupported distance unit conversion: {from_unit!r} -> {to_unit!r}.")


def format_distance(distance_value: Optional[float], distance_unit: Optional[str]) -> str:
    if distance_value is None:
        return "distance unknown"
    unit = (distance_unit or "").lower() or "unit?"
    return f"{distance_value:.1f} {unit}"
