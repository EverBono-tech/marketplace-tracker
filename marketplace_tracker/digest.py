"""Concise digest generator: New nearby, Price drops, Watching, Source freshness, and Unknowns."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Optional

from .db import TrackerDB
from .models import format_price
from .parser import normalize_date, today_iso
from .providers import compute_source_freshness


def default_since_date(days: int = 7) -> str:
    return (date.today() - timedelta(days=days)).isoformat()


def _format_delta(prev_cents: int, prev_curr: Optional[str], curr_cents: int, curr_curr: Optional[str]) -> str:
    if (prev_curr or None) != (curr_curr or None):
        return "currency changed"
    diff = curr_cents - prev_cents
    sign = "+" if diff > 0 else "-"
    abs_diff = abs(diff)
    delta_txt = format_price(abs_diff, curr_curr)
    if prev_cents > 0:
        pct = (diff / prev_cents) * 100
        return f"{sign}{delta_txt} ({pct:+.1f}%)"
    return f"{sign}{delta_txt}"


def generate_digest(
    db: TrackerDB,
    *,
    since: Optional[str] = None,
    include_archived: bool = False,
    now: Optional[datetime] = None,
) -> dict[str, Any]:
    """Build structured digest data from the local database."""
    since_date = normalize_date(since) or default_since_date(7)
    generated_on = today_iso()
    listings = db.list_listings(include_archived=include_archived, sort="recent")
    source_freshness = [
        compute_source_freshness(row, now=now) for row in db.list_source_statuses()
    ]
    stale_sources = [s for s in source_freshness if s["is_stale"]]

    newly_seen: list[dict[str, Any]] = []
    new_nearby_confirmed: list[dict[str, Any]] = []
    new_nearby_distance_unknown: list[dict[str, Any]] = []
    new_outside_radius: list[dict[str, Any]] = []
    price_changes: list[dict[str, Any]] = []
    price_drops: list[dict[str, Any]] = []
    other_price_changes: list[dict[str, Any]] = []
    watching: list[dict[str, Any]] = []
    unknown_counts: dict[str, int] = {
        "price": 0,
        "currency": 0,
        "source link": 0,
        "source": 0,
        "coarse area": 0,
        "listing date": 0,
        "distance": 0,
    }
    unknown_items: list[dict[str, Any]] = []

    for item in listings:
        matches = item.get("watchlist_matches") or []
        base_entry = {
            "id": item["id"],
            "title": item["title"],
            "source": item["source"],
            "data_kind": item.get("data_kind", "observed"),
            "canonical_url": item["canonical_url"],
            "price_display": item["price_display"],
            "coarse_area": item["coarse_area"],
            "distance_display": item.get("distance_display", "distance unknown"),
            "distance_value": item.get("distance_value"),
            "distance_unit": item.get("distance_unit"),
            "delivery_option": item.get("delivery_option"),
            "listed_at": item["listed_at"],
            "first_seen_at": item["first_seen_at"],
            "last_seen_at": item["last_seen_at"],
            "captured_at": item.get("captured_at"),
            "status": item["status"],
            "favorite": item["favorite"],
            "unknowns": item["unknowns"],
            "watchlist_matches": matches,
        }

        if item["first_seen_at"] >= since_date:
            newly_seen.append(base_entry)
            if matches:
                if any(m["distance_status"] == "within_radius" for m in matches):
                    new_nearby_confirmed.append(base_entry)
                elif any(m["distance_status"] in {"distance_unknown", "no_radius"} for m in matches):
                    new_nearby_distance_unknown.append(base_entry)
                else:
                    new_outside_radius.append(base_entry)
            elif item.get("distance_value") is None:
                # No watchlist match yet, still keep distance unknown visible without inventing one.
                new_nearby_distance_unknown.append(base_entry)

        history = item.get("price_history") or []
        if len(history) >= 2:
            latest = history[-1]
            previous = history[-2]
            if latest["observed_at"] >= since_date:
                change = dict(base_entry)
                change["previous_price_display"] = previous["price_display"]
                change["previous_observed_at"] = previous["observed_at"]
                change["latest_observed_at"] = latest["observed_at"]
                change["delta_display"] = _format_delta(
                    int(previous["price_cents"]),
                    previous["currency"],
                    int(latest["price_cents"]),
                    latest["currency"],
                )
                direction = (
                    "currency_changed"
                    if (previous["currency"] or None) != (latest["currency"] or None)
                    else ("down" if latest["price_cents"] < previous["price_cents"] else "up")
                )
                change["direction"] = direction
                price_changes.append(change)
                if direction == "down":
                    price_drops.append(change)
                else:
                    other_price_changes.append(change)

        if item["favorite"] or item["status"] == "watching":
            watching.append(base_entry)

        if item["unknowns"]:
            for label in item["unknowns"]:
                unknown_counts[label] = unknown_counts.get(label, 0) + 1
            unknown_items.append(base_entry)

    return {
        "generated_on": generated_on,
        "since": since_date,
        "totals": {
            "active_listings": len(listings),
            "newly_seen": len(newly_seen),
            "new_nearby_confirmed": len(new_nearby_confirmed),
            "new_nearby_distance_unknown": len(new_nearby_distance_unknown),
            "price_changes": len(price_changes),
            "price_drops": len(price_drops),
            "other_price_changes": len(other_price_changes),
            "watching": len(watching),
            "followed": len(watching),
            "sources_total": len(source_freshness),
            "sources_stale": len(stale_sources),
            "with_unknowns": len(unknown_items),
        },
        "new_nearby": {
            "confirmed": new_nearby_confirmed,
            "distance_unknown": new_nearby_distance_unknown,
            "outside_radius": new_outside_radius,
        },
        "price_drops": price_drops,
        "other_price_changes": other_price_changes,
        "watching": watching,
        "source_freshness": source_freshness,
        # Backwards-compatible aliases
        "newly_seen": newly_seen,
        "price_changes": price_changes,
        "followed": watching,
        "unknown_counts": {k: v for k, v in unknown_counts.items() if v > 0},
        "unknown_items": unknown_items,
    }


def _link_md(url: Optional[str], source: Optional[str]) -> str:
    label = source or "link"
    if url:
        return f"[{label}]({url})"
    if source:
        return f"{source} (no link)"
    return "unknown source (no link)"


def _kind_tag(item: dict[str, Any]) -> str:
    return " [SYNTHETIC]" if item.get("data_kind") == "synthetic" else ""


def render_digest_markdown(digest: dict[str, Any]) -> str:
    """Render a concise human-readable Markdown digest."""
    totals = digest["totals"]
    lines = [
        f"# Marketplace Tracker Digest (since {digest['since']})",
        "",
        (
            f"Generated {digest['generated_on']} | "
            f"{totals['active_listings']} active | "
            f"{totals['new_nearby_confirmed']} nearby confirmed | "
            f"{totals['new_nearby_distance_unknown']} distance unknown | "
            f"{totals['price_drops']} price drops | "
            f"{totals['watching']} watching | "
            f"{totals['sources_stale']} stale/error/unsynced sources"
        ),
        "",
        (
            "> Notice: Independent project (not affiliated with Meta/Facebook or eBay). "
            "Demo fixtures and refreshes are fictional/simulated; Facebook is manual-only. "
            "Prices, distance, availability, and status may be incomplete or stale — verify at the source. "
            "Not an endorsement, valuation, or guarantee."
        ),
        "",
        "## New Nearby",
    ]

    confirmed = digest["new_nearby"]["confirmed"]
    dist_unknown = digest["new_nearby"]["distance_unknown"]
    if confirmed:
        for item in confirmed:
            regions = ", ".join(
                f"{m['watchlist_name']}"
                for m in (item.get("watchlist_matches") or [])
                if m["distance_status"] == "within_radius"
            )
            region_txt = f" | watchlist: {regions}" if regions else ""
            lines.append(
                f"- **{item['title']}**{_kind_tag(item)} — {item['price_display']} | "
                f"{item['distance_display']} | {item['coarse_area'] or 'area unknown'} | "
                f"{_link_md(item['canonical_url'], item['source'])}{region_txt}"
            )
    else:
        lines.append("- No confirmed within-radius listings in this window.")

    if dist_unknown:
        lines.append("")
        lines.append("### Newly Seen — Distance Unknown (never invented)")
        for item in dist_unknown:
            lines.append(
                f"- **{item['title']}**{_kind_tag(item)} — {item['price_display']} | "
                f"distance unknown | {item['coarse_area'] or 'area unknown'} | "
                f"{_link_md(item['canonical_url'], item['source'])}"
            )

    lines.extend(["", "## Price Drops"])
    if digest["price_drops"]:
        for item in digest["price_drops"]:
            lines.append(
                f"- **{item['title']}**{_kind_tag(item)}: {item['previous_price_display']} -> {item['price_display']} "
                f"({item['delta_display']}) | {item['distance_display']} | "
                f"{_link_md(item['canonical_url'], item['source'])}"
            )
    else:
        lines.append("- None in this window.")

    if digest["other_price_changes"]:
        lines.extend(["", "## Other Price Changes (Increases / Currency Changes)"])
        for item in digest["other_price_changes"]:
            lines.append(
                f"- **{item['title']}**{_kind_tag(item)}: {item['previous_price_display']} -> {item['price_display']} "
                f"({item['delta_display']}) | {_link_md(item['canonical_url'], item['source'])}"
            )

    lines.extend(["", "## Watching"])
    if digest["watching"]:
        for item in digest["watching"]:
            tag = "favorite" if item["favorite"] else item["status"]
            lines.append(
                f"- **{item['title']}**{_kind_tag(item)} [{tag}, status: {item['status']}] — "
                f"{item['price_display']} | {item['distance_display']} | "
                f"{_link_md(item['canonical_url'], item['source'])}"
            )
    else:
        lines.append("- No followed or watching listings yet.")

    lines.extend(["", "## Source Freshness"])
    if digest["source_freshness"]:
        for src in digest["source_freshness"]:
            last_ok = src["last_success_at"] or "never"
            err_suffix = f" | error: {src['last_error']}" if src.get("last_error") else ""
            retry_suffix = f" | next retry: {src['next_retry_at']}" if src.get("next_retry_at") else ""
            lines.append(
                f"- **{src['source']}** [{src['integration_mode']}] — status: **{src['freshness']}** | "
                f"last success: {last_ok} | failures: {src['consecutive_failures']}{err_suffix}{retry_suffix}"
            )
    else:
        lines.append("- No sources recorded yet.")

    lines.extend(["", "## Clear Unknowns"])
    if digest["unknown_counts"]:
        summary_parts = [f"{count} missing {field}" for field, count in digest["unknown_counts"].items()]
        lines.append("- Summary: " + ", ".join(summary_parts) + ".")
        for item in digest["unknown_items"]:
            lines.append(f"- {item['title']}{_kind_tag(item)}: missing {', '.join(item['unknowns'])}")
    else:
        lines.append("- No missing key fields among active listings.")

    return "\n".join(lines) + "\n"
