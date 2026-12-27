"""eBay Buy Browse API local pickup filter contract and clearly labeled synthetic fake.

Official filter documentation reference:
https://developer.ebay.com/api-docs/buy/ref-buy-browse-filters.html

No live eBay API calls, OAuth enrollment, or network requests are performed here.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote_plus

from ..models import ListingInput, VALID_RADIUS_UNITS
from ..parser import canonicalize_url, normalize_date, parse_price
from .base import LocalPickupQuery, ProviderFetchResult

EBAY_BROWSE_FILTERS_DOC_URL = "https://developer.ebay.com/api-docs/buy/ref-buy-browse-filters.html"
DELIVERY_LOCAL_PICKUP = "SELLER_ARRANGED_LOCAL_PICKUP"
DEFAULT_SYNTHETIC_FIXTURE = Path(__file__).resolve().parent.parent.parent / "fixtures" / "synthetic_ebay_browse.json"


@dataclass(frozen=True)
class EbayLocalPickupFilter:
    """Validated local pickup filter matching eBay Browse's 5-parameter dependency rule."""

    pickup_country: str
    pickup_postal_code: str
    pickup_radius: float
    pickup_radius_unit: str
    delivery_options: str = DELIVERY_LOCAL_PICKUP

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[A-Z]{2}", self.pickup_country):
            raise ValueError(f"pickupCountry must be a 2-letter ISO code, got {self.pickup_country!r}.")
        if not self.pickup_postal_code.strip():
            raise ValueError("pickupPostalCode is required for local pickup queries.")
        if self.pickup_radius <= 0:
            raise ValueError("pickupRadius must be greater than 0.")
        if self.pickup_radius_unit not in VALID_RADIUS_UNITS:
            raise ValueError(f"pickupRadiusUnit must be 'mi' or 'km', got {self.pickup_radius_unit!r}.")
        if self.delivery_options != DELIVERY_LOCAL_PICKUP:
            raise ValueError(
                f"deliveryOptions must be {DELIVERY_LOCAL_PICKUP!r} for local pickup filtering."
            )

    @classmethod
    def from_query(cls, query: LocalPickupQuery) -> "EbayLocalPickupFilter":
        return cls(
            pickup_country=query.country.strip().upper(),
            pickup_postal_code=query.postal_code.strip().upper(),
            pickup_radius=float(query.radius),
            pickup_radius_unit=query.radius_unit.strip().lower(),
            delivery_options=query.delivery_option or DELIVERY_LOCAL_PICKUP,
        )

    def build_filter_string(self) -> str:
        """Build the documented eBay Browse filter expression."""
        radius_str = (
            str(int(self.pickup_radius))
            if float(self.pickup_radius).is_integer()
            else f"{self.pickup_radius:g}"
        )
        return (
            f"pickupCountry:{self.pickup_country},"
            f"pickupPostalCode:{self.pickup_postal_code},"
            f"pickupRadius:{radius_str},"
            f"pickupRadiusUnit:{self.pickup_radius_unit},"
            f"deliveryOptions:{{{self.delivery_options}}}"
        )

    def build_request_preview(self, keywords: str = "") -> str:
        """Return a non-executing request preview string for inspection/QA only."""
        params = []
        if keywords.strip():
            params.append(f"q={quote_plus(keywords.strip())}")
        params.append(f"filter={quote_plus(self.build_filter_string())}")
        return f"DRY-RUN /buy/browse/v1/item_summary/search?{'&'.join(params)}"


class SyntheticEbayBrowseProvider:
    """Offline synthetic fake for eBay Browse local pickup (reads local JSON fixtures only)."""

    name = "ebay-browse-synthetic"
    is_synthetic = True
    supports_scheduled_refresh = True

    def __init__(
        self,
        *,
        fixture_path: Path | str = DEFAULT_SYNTHETIC_FIXTURE,
        snapshot: str = "initial",
        simulate_failures: int = 0,
    ) -> None:
        self.fixture_path = Path(fixture_path)
        self.snapshot = snapshot
        self._remaining_failures = max(0, int(simulate_failures))

    def fetch(self, query: LocalPickupQuery) -> ProviderFetchResult:
        if self._remaining_failures > 0:
            self._remaining_failures -= 1
            raise RuntimeError("Simulated transient synthetic provider error (HTTP 503 stand-in).")

        pickup_filter = EbayLocalPickupFilter.from_query(query)
        payload = json.loads(self.fixture_path.read_text(encoding="utf-8"))
        snapshots: dict[str, list[dict[str, Any]]] = payload.get("snapshots", {})
        if self.snapshot not in snapshots:
            raise ValueError(
                f"Unknown synthetic snapshot {self.snapshot!r}; available: {', '.join(sorted(snapshots))}."
            )

        fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        warnings: list[str] = []
        items: list[ListingInput] = []
        for raw in snapshots[self.snapshot]:
            if raw.get("pickup_postal_code") and raw["pickup_postal_code"].upper() != pickup_filter.pickup_postal_code:
                continue
            clean_url, canonical_url, url_warn = canonicalize_url(raw.get("url"))
            if url_warn:
                warnings.append(url_warn)
            cents, curr, price_warn = parse_price(str(raw.get("price", "")), raw.get("currency"))
            if price_warn:
                warnings.append(price_warn)

            dist_val = raw.get("distance_value")
            dist_unit = raw.get("distance_unit")
            items.append(
                ListingInput(
                    title=str(raw["title"]),
                    source=self.name,
                    url=clean_url,
                    canonical_url=canonical_url,
                    price_cents=cents,
                    currency=curr,
                    coarse_area=raw.get("coarse_area"),
                    listed_at=normalize_date(raw.get("listed_at")),
                    seen_at=normalize_date(raw.get("seen_at")) or fetched_at[:10],
                    status="new",
                    favorite=False,
                    notes=str(raw.get("notes") or "").strip(),
                    origin=f"synthetic:{self.snapshot}",
                    data_kind="synthetic",
                    distance_value=float(dist_val) if dist_val is not None else None,
                    distance_unit=str(dist_unit).lower() if dist_unit else None,
                    delivery_option=raw.get("delivery_option") or DELIVERY_LOCAL_PICKUP,
                    captured_at=fetched_at,
                )
            )

        return ProviderFetchResult(
            source=self.name,
            is_synthetic=True,
            items=items,
            fetched_at=fetched_at,
            request_preview=pickup_filter.build_request_preview(query.keywords),
            notes=(
                f"SYNTHETIC fixture ({self.snapshot}) — not live eBay data. "
                f"Filter contract: {EBAY_BROWSE_FILTERS_DOC_URL}"
            ),
            warnings=warnings,
        )


class DisabledLiveEbayBrowseProvider:
    """Placeholder contract for future approved live eBay Browse API access.

    No HTTP client, OAuth flow, or credentials exist in this MVP.
    """

    name = "ebay-browse"
    is_synthetic = False
    supports_scheduled_refresh = True

    def fetch(self, query: LocalPickupQuery) -> ProviderFetchResult:
        # Still validates filter contract so configuration issues surface early.
        _ = EbayLocalPickupFilter.from_query(query)
        raise NotImplementedError(
            "Live eBay Browse API calls are disabled until approved API access and credentials "
            f"are configured. See {EBAY_BROWSE_FILTERS_DOC_URL}"
        )
