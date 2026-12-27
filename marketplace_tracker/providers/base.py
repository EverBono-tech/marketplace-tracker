"""Source-neutral provider contract, capped retry/backoff, freshness, and scheduled refresh design."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Optional, Protocol

from ..db import TrackerDB
from ..models import ListingInput, MANUAL_ONLY_SOURCES


def _parse_iso(ts: Optional[str]) -> Optional[datetime]:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _utc_now(now: Optional[datetime] = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    return now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)


@dataclass(frozen=True)
class LocalPickupQuery:
    """Parameters for a local-pickup provider query (postal code only, never GPS)."""

    country: str
    postal_code: str
    radius: float
    radius_unit: str = "mi"
    delivery_option: str = "SELLER_ARRANGED_LOCAL_PICKUP"
    keywords: str = ""
    max_price_cents: Optional[int] = None
    currency: Optional[str] = None


@dataclass
class ProviderFetchResult:
    """Result returned by a provider fetch call."""

    source: str
    is_synthetic: bool
    items: list[ListingInput]
    fetched_at: str
    request_preview: str = ""
    notes: str = ""
    warnings: list[str] = field(default_factory=list)


class ListingProvider(Protocol):
    """Contract that future authorized providers (and synthetic fakes) implement."""

    name: str
    is_synthetic: bool
    supports_scheduled_refresh: bool

    def fetch(self, query: LocalPickupQuery) -> ProviderFetchResult:
        """Fetch normalized listings for a local pickup query."""
        ...


@dataclass(frozen=True)
class RetryPolicy:
    """Capped exponential backoff policy for scheduled or manual provider refreshes."""

    max_attempts: int = 3
    base_delay_seconds: int = 30
    max_delay_seconds: int = 300

    def backoff_seconds(self, attempt: int) -> int:
        if attempt <= 0:
            return self.base_delay_seconds
        delay = self.base_delay_seconds * (2 ** (attempt - 1))
        return min(delay, self.max_delay_seconds)


def compute_source_freshness(status_row: dict[str, Any], *, now: Optional[datetime] = None) -> dict[str, Any]:
    """Return freshness status for a source without ever hiding stale or error states."""
    ref_now = _utc_now(now)
    mode = status_row.get("integration_mode") or "local-import"
    last_status = status_row.get("last_status") or "never"
    last_success_dt = _parse_iso(status_row.get("last_success_at"))
    stale_after_mins = int(status_row.get("stale_after_minutes") or 1440)
    age_minutes: Optional[int] = None
    if last_success_dt is not None:
        age_minutes = max(0, int((ref_now - last_success_dt).total_seconds() // 60))

    if last_status == "error":
        freshness = "error"
    elif last_success_dt is None:
        freshness = "manual_only" if mode == "manual-only" else "never_synced"
    elif age_minutes is not None and age_minutes > stale_after_mins:
        freshness = "stale"
    elif mode == "manual-only":
        freshness = "manual_only"
    else:
        freshness = "fresh"

    enriched = dict(status_row)
    enriched["freshness"] = freshness
    enriched["age_minutes"] = age_minutes
    enriched["is_stale"] = freshness in {"stale", "error", "never_synced"}
    return enriched


def run_provider_refresh(
    db: TrackerDB,
    provider: ListingProvider,
    query: LocalPickupQuery,
    *,
    retry_policy: RetryPolicy = RetryPolicy(),
    watchlist_id: Optional[int] = None,
    now: Optional[datetime] = None,
    sleep_fn=None,
) -> dict[str, Any]:
    """Run a provider fetch with capped retries/backoff, recording idempotent events and freshness."""
    if provider.name in MANUAL_ONLY_SOURCES or not provider.supports_scheduled_refresh:
        raise ValueError(
            f"Source {provider.name!r} is manual-only (no login, scraping, or automated polling allowed)."
        )

    attempt_time = _utc_now(now)
    attempt_iso = attempt_time.isoformat(timespec="seconds")
    integration_mode = "synthetic-provider" if provider.is_synthetic else "authorized-provider"
    attempts = 0
    backoff_schedule: list[int] = []
    last_error: Optional[str] = None
    result: Optional[ProviderFetchResult] = None

    while attempts < retry_policy.max_attempts:
        attempts += 1
        try:
            result = provider.fetch(query)
            break
        except Exception as exc:  # noqa: BLE001 - capture transient provider failure for backoff
            last_error = f"{type(exc).__name__}: {exc}"
            if attempts < retry_policy.max_attempts:
                delay = retry_policy.backoff_seconds(attempts)
                backoff_schedule.append(delay)
                if sleep_fn is not None:
                    sleep_fn(delay)

    if result is None:
        existing_rows = {r["source"]: r for r in db.list_source_statuses()}
        prev_failures = int(existing_rows.get(provider.name, {}).get("consecutive_failures", 0))
        failures = prev_failures + 1
        next_retry = (attempt_time + timedelta(seconds=retry_policy.backoff_seconds(failures))).isoformat(
            timespec="seconds"
        )
        db.record_source_sync_outcome(
            provider.name,
            integration_mode=integration_mode,
            ok=False,
            attempted_at=attempt_iso,
            item_count=0,
            error=last_error or "Unknown provider error",
            consecutive_failures=failures,
            next_retry_at=next_retry,
            notes="SYNTHETIC provider failed; retry/backoff scheduled." if provider.is_synthetic else "Refresh failed.",
        )
        return {
            "ok": False,
            "source": provider.name,
            "is_synthetic": provider.is_synthetic,
            "attempts": attempts,
            "backoff_seconds": backoff_schedule,
            "error": last_error,
            "next_retry_at": next_retry,
            "consecutive_failures": failures,
        }

    for item in result.items:
        if watchlist_id is not None and item.watchlist_id is None:
            item.watchlist_id = watchlist_id
        item.captured_at = result.fetched_at or attempt_iso

    summary = db.import_batch(result.items, record_source_status=False, captured_at=attempt_iso)
    summary.warnings = result.warnings + summary.warnings
    db.record_source_sync_outcome(
        provider.name,
        integration_mode=integration_mode,
        ok=True,
        attempted_at=attempt_iso,
        item_count=len(result.items),
        error=None,
        consecutive_failures=0,
        next_retry_at=None,
        notes=result.notes,
    )
    return {
        "ok": True,
        "source": provider.name,
        "is_synthetic": provider.is_synthetic,
        "attempts": attempts,
        "backoff_seconds": backoff_schedule,
        "request_preview": result.request_preview,
        "fetched_at": result.fetched_at,
        "summary": summary.to_dict(),
    }


def build_refresh_plan(
    watchlists: list[dict[str, Any]],
    source_statuses: list[dict[str, Any]],
    *,
    now: Optional[datetime] = None,
) -> list[dict[str, Any]]:
    """Design-only scheduled refresh planner (does NOT execute network polling).

    Respects manual-only sources (never schedules Facebook) and active backoff windows.
    """
    ref_now = _utc_now(now)
    by_source = {row["source"]: compute_source_freshness(row, now=ref_now) for row in source_statuses}
    plan: list[dict[str, Any]] = []

    for wl in watchlists:
        if not wl.get("enabled"):
            continue
        source = wl.get("source_filter") or "ebay-browse-synthetic"
        if source in MANUAL_ONLY_SOURCES:
            plan.append(
                {
                    "watchlist_id": wl["id"],
                    "watchlist_name": wl["name"],
                    "region_label": wl.get("region_label") or "",
                    "source": source,
                    "action": "manual_only",
                    "reason": "Manual share/paste/import only; auto-polling disabled.",
                    "next_due_at": None,
                }
            )
            continue

        status = by_source.get(source)
        interval_mins = int(wl.get("refresh_interval_minutes") or 60)
        if status and status.get("next_retry_at"):
            retry_dt = _parse_iso(status["next_retry_at"])
            if retry_dt and retry_dt > ref_now:
                plan.append(
                    {
                        "watchlist_id": wl["id"],
                        "watchlist_name": wl["name"],
                        "region_label": wl.get("region_label") or "",
                        "source": source,
                        "action": "backoff_wait",
                        "reason": f"Waiting for retry backoff until {status['next_retry_at']}.",
                        "next_due_at": status["next_retry_at"],
                    }
                )
                continue

        last_success_dt = _parse_iso(status.get("last_success_at")) if status else None
        if last_success_dt is None:
            plan.append(
                {
                    "watchlist_id": wl["id"],
                    "watchlist_name": wl["name"],
                    "region_label": wl.get("region_label") or "",
                    "source": source,
                    "action": "due_now",
                    "reason": "Never synced yet.",
                    "next_due_at": ref_now.isoformat(timespec="seconds"),
                }
            )
        else:
            next_due = last_success_dt + timedelta(minutes=interval_mins)
            due = ref_now >= next_due
            plan.append(
                {
                    "watchlist_id": wl["id"],
                    "watchlist_name": wl["name"],
                    "region_label": wl.get("region_label") or "",
                    "source": source,
                    "action": "due_now" if due else "scheduled",
                    "reason": f"Interval {interval_mins}m since last success.",
                    "next_due_at": next_due.isoformat(timespec="seconds"),
                }
            )

    return plan
