"""SQLite persistence layer with dedupe, price history, watchlists, events, and source freshness."""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from .models import (
    ImportSummary,
    ListingInput,
    MANUAL_ONLY_SOURCES,
    VALID_DATA_KINDS,
    VALID_RADIUS_UNITS,
    VALID_STATUSES,
    compute_unknowns,
    convert_distance,
    format_distance,
    format_price,
)
from .parser import (
    canonicalize_url,
    compute_dedupe_keys,
    normalize_date,
    normalize_key_token,
    normalize_postal_code,
    normalize_source,
    normalize_status,
    normalize_text,
    parse_price,
    today_iso,
)

DEFAULT_DB_PATH = Path("data") / "marketplace.db"
DEFAULT_DEMO_DB_PATH = Path("data") / "marketplace-demo.db"
DEMO_DB_MARKER_KEY = "database_kind"
DEMO_DB_MARKER_VALUE = "marketplace-tracker-demo"
SQLITE_HEADER = b"SQLite format 3\x00"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS tracker_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS watchlists (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    region_label TEXT NOT NULL DEFAULT '',
    country TEXT,
    postal_code TEXT,
    radius REAL,
    radius_unit TEXT NOT NULL DEFAULT 'mi',
    keywords TEXT NOT NULL DEFAULT '',
    max_price_cents INTEGER,
    currency TEXT,
    source_filter TEXT,
    refresh_interval_minutes INTEGER NOT NULL DEFAULT 60,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS listings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dedupe_key TEXT NOT NULL UNIQUE,
    fallback_key TEXT NOT NULL,
    title TEXT NOT NULL,
    source TEXT,
    url TEXT,
    canonical_url TEXT,
    price_cents INTEGER,
    currency TEXT,
    coarse_area TEXT,
    listed_at TEXT,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'new',
    favorite INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    data_kind TEXT NOT NULL DEFAULT 'observed',
    distance_value REAL,
    distance_unit TEXT,
    delivery_option TEXT,
    watchlist_id INTEGER,
    captured_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (watchlist_id) REFERENCES watchlists(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_listings_fallback_key ON listings(fallback_key);
CREATE INDEX IF NOT EXISTS idx_listings_status ON listings(status);
CREATE INDEX IF NOT EXISTS idx_listings_favorite ON listings(favorite);
CREATE INDEX IF NOT EXISTS idx_listings_first_seen ON listings(first_seen_at);
CREATE INDEX IF NOT EXISTS idx_listings_last_seen ON listings(last_seen_at);
CREATE INDEX IF NOT EXISTS idx_listings_source ON listings(source);

CREATE TABLE IF NOT EXISTS price_observations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    listing_id INTEGER NOT NULL,
    price_cents INTEGER NOT NULL,
    currency TEXT,
    observed_at TEXT NOT NULL,
    origin TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (listing_id) REFERENCES listings(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_price_obs_listing ON price_observations(listing_id, observed_at, id);

CREATE TABLE IF NOT EXISTS price_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_key TEXT NOT NULL UNIQUE,
    listing_id INTEGER NOT NULL,
    previous_price_cents INTEGER,
    previous_currency TEXT,
    price_cents INTEGER NOT NULL,
    currency TEXT,
    observed_at TEXT NOT NULL,
    origin TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (listing_id) REFERENCES listings(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_price_events_listing ON price_events(listing_id, observed_at, id);

CREATE TABLE IF NOT EXISTS source_sync_status (
    source TEXT PRIMARY KEY,
    integration_mode TEXT NOT NULL DEFAULT 'local-import',
    last_attempt_at TEXT,
    last_success_at TEXT,
    last_status TEXT NOT NULL DEFAULT 'never',
    last_error TEXT,
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    next_retry_at TEXT,
    stale_after_minutes INTEGER NOT NULL DEFAULT 1440,
    last_item_count INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
"""

MIGRATION_COLUMNS = (
    ("data_kind", "TEXT NOT NULL DEFAULT 'observed'"),
    ("distance_value", "REAL"),
    ("distance_unit", "TEXT"),
    ("delivery_option", "TEXT"),
    ("watchlist_id", "INTEGER"),
    ("captured_at", "TEXT"),
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _compute_price_event_key(
    listing_id: int,
    observed_at: str,
    price_cents: int,
    currency: Optional[str],
    origin: str,
) -> str:
    raw = f"{listing_id}|{observed_at}|{price_cents}|{currency or ''}|{origin}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _parse_keywords(raw: str) -> list[str]:
    if not raw or not raw.strip():
        return []
    return [tok.strip().lower() for tok in re.split(r"[,;]+", raw) if tok.strip()]


def _same_path_or_file(path_a: Path, path_b: Path) -> bool:
    """Return True if two paths resolve to the same target or underlying file."""
    if path_a.resolve(strict=False) == path_b.resolve(strict=False):
        return True
    if path_a.exists() and path_b.exists():
        try:
            return os.path.samefile(path_a, path_b)
        except OSError:
            return False
    return False


def check_demo_db_target(
    db_path: Path | str,
    *,
    default_user_db: Path | str = DEFAULT_DB_PATH,
    default_demo_db: Path | str = DEFAULT_DEMO_DB_PATH,
) -> tuple[bool, bool, str]:
    """Read-only guard executed before any directory creation or SQLite writes.

    Returns (allowed, is_existing_demo, reason).
    - Refuses the default user DB path (including resolved aliases/symlinks/hardlinks),
      directories, SQLite sidecar paths, non-SQLite/unknown files, orphan sidecars,
      and any existing unmarked/ordinary/legacy SQLite database.
    """
    target = Path(db_path)
    user_default = Path(default_user_db)
    demo_default = Path(default_demo_db)

    if str(target) == ":memory:":
        return True, False, "in-memory database"

    if target.name.lower().endswith(("-wal", "-shm", "-journal")):
        return (
            False,
            False,
            f"'{target}' looks like a SQLite sidecar file; choose a separate database path",
        )

    if _same_path_or_file(target, user_default):
        return (
            False,
            False,
            f"'{target}' targets the normal default database ('{user_default}'). "
            f"Omit --db to use '{demo_default}' or choose a new path with --db",
        )

    if target.exists() and target.is_dir():
        return False, False, f"'{target}' is a directory; choose a new database file path"

    sidecars = [Path(f"{target}{suffix}") for suffix in ("-wal", "-shm", "-journal")]
    existing_sidecars = [p for p in sidecars if p.exists()]

    if not target.exists():
        if existing_sidecars:
            return (
                False,
                False,
                f"SQLite sidecar file(s) already exist for '{target}'; choose a new path",
            )
        return True, False, "new demo database"

    try:
        with target.open("rb") as fh:
            header = fh.read(len(SQLITE_HEADER))
    except OSError as exc:
        return False, False, f"could not read '{target}' ({exc}); choose a new path"

    if header != SQLITE_HEADER:
        return (
            False,
            False,
            f"'{target}' is not a recognized SQLite database file; left untouched",
        )

    # Open strictly read-only so ordinary/unknown/legacy DBs are never altered.
    uri = target.resolve().as_uri()
    query = "mode=ro" if existing_sidecars else "mode=ro&immutable=1"
    conn: Optional[sqlite3.Connection] = None
    try:
        conn = sqlite3.connect(f"{uri}?{query}", uri=True)
        has_meta = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'tracker_meta'"
        ).fetchone()
        if not has_meta:
            return (
                False,
                False,
                f"'{target}' is an existing unmarked or legacy database; left untouched",
            )
        row = conn.execute(
            "SELECT value FROM tracker_meta WHERE key = ?",
            (DEMO_DB_MARKER_KEY,),
        ).fetchone()
        if row is None or row[0] != DEMO_DB_MARKER_VALUE:
            return (
                False,
                False,
                f"'{target}' is an existing non-demo database; left untouched",
            )
        return True, True, "verified demo database"
    except sqlite3.Error as exc:
        return (
            False,
            False,
            f"could not inspect '{target}' safely ({exc}); left untouched",
        )
    finally:
        if conn is not None:
            conn.close()


class TrackerDB:
    """Thin SQLite wrapper for listings, price observations/events, watchlists, and source freshness."""

    def __init__(self, db_path: Path | str = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON;")
        self.conn.execute("PRAGMA journal_mode = WAL;")
        self.init_schema()
        self._rebuilding_demo = False

    def init_schema(self) -> None:
        self.conn.executescript(SCHEMA_SQL)
        existing_cols = {
            row["name"] for row in self.conn.execute("PRAGMA table_info(listings)").fetchall()
        }
        for col_name, col_def in MIGRATION_COLUMNS:
            if col_name not in existing_cols:
                self.conn.execute(f"ALTER TABLE listings ADD COLUMN {col_name} {col_def}")
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "TrackerDB":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def is_demo_db(self) -> bool:
        """Return True only when this database carries the durable demo marker."""
        row = self.conn.execute(
            "SELECT value FROM tracker_meta WHERE key = ?",
            (DEMO_DB_MARKER_KEY,),
        ).fetchone()
        return row is not None and row["value"] == DEMO_DB_MARKER_VALUE

    def mark_as_demo_db(self) -> None:
        """Persist the durable demo-only database marker."""
        self.conn.execute(
            """
            INSERT INTO tracker_meta (key, value)
            VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (DEMO_DB_MARKER_KEY, DEMO_DB_MARKER_VALUE),
        )
        self.conn.commit()

    def _commit_write(self) -> None:
        if not self._rebuilding_demo:
            self.conn.commit()

    @contextmanager
    def rebuild_demo(self) -> Iterator[None]:
        """Clear and reload a marked demo database in one transaction."""
        tables_to_clear = (
            "price_events",
            "price_observations",
            "listings",
            "watchlists",
            "source_sync_status",
        )
        self.conn.execute("BEGIN IMMEDIATE")
        self._rebuilding_demo = True
        try:
            with self.conn:
                if not self.is_demo_db():
                    raise ValueError("Refusing to reset a database that is not marked as a demo database.")
                for table in tables_to_clear:
                    self.conn.execute(f"DELETE FROM {table}")
                has_seq = self.conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sqlite_sequence'"
                ).fetchone()
                if has_seq:
                    placeholders = ", ".join("?" for _ in tables_to_clear)
                    self.conn.execute(
                        f"DELETE FROM sqlite_sequence WHERE name IN ({placeholders})",
                        tables_to_clear,
                    )
                yield
        finally:
            self._rebuilding_demo = False

    def _find_existing_for_upsert(
        self,
        item: ListingInput,
        dedupe_key: str,
        fallback_key: str,
    ) -> tuple[Optional[sqlite3.Row], Optional[str]]:
        """Find matching listing row and optional warning."""
        row = self.conn.execute(
            "SELECT * FROM listings WHERE dedupe_key = ?",
            (dedupe_key,),
        ).fetchone()
        if row:
            return row, None

        candidates = self.conn.execute(
            "SELECT * FROM listings WHERE fallback_key = ? ORDER BY id ASC",
            (fallback_key,),
        ).fetchall()
        if item.canonical_url:
            no_url_matches = [c for c in candidates if not c["canonical_url"]]
            if len(no_url_matches) == 1:
                return no_url_matches[0], None
            if len(no_url_matches) > 1:
                return None, f"Multiple URL-less matches found for {item.title!r}; inserted separately."
        else:
            if len(candidates) == 1:
                return candidates[0], None
            if len(candidates) > 1:
                return None, f"Multiple fallback matches found for {item.title!r}; inserted separately."

        norm_source = normalize_key_token(item.source)
        norm_title = normalize_key_token(item.title)
        if norm_source and norm_title:
            same_source = self.conn.execute(
                "SELECT * FROM listings WHERE lower(COALESCE(source, '')) = ?",
                (item.source.lower() if item.source else "",),
            ).fetchall()
            partial_matches: list[sqlite3.Row] = []
            for cand in same_source:
                if normalize_key_token(cand["title"]) != norm_title:
                    continue
                if item.canonical_url and cand["canonical_url"] and cand["canonical_url"] != item.canonical_url:
                    continue
                if not item.coarse_area or not cand["coarse_area"]:
                    partial_matches.append(cand)
            if len(partial_matches) == 1:
                return partial_matches[0], None
            if len(partial_matches) > 1:
                return None, f"Ambiguous area-less match for {item.title!r}; inserted separately."

        return None, None

    def _record_price_observation(
        self,
        listing_id: int,
        price_cents: int,
        currency: Optional[str],
        observed_at: str,
        origin: str,
    ) -> bool:
        """Record a price observation and idempotent price event when price or currency changes."""
        latest = self.conn.execute(
            """
            SELECT price_cents, currency, observed_at
            FROM price_observations
            WHERE listing_id = ?
            ORDER BY observed_at DESC, id DESC
            LIMIT 1
            """,
            (listing_id,),
        ).fetchone()
        if latest is not None:
            if latest["price_cents"] == price_cents and (latest["currency"] or None) == (currency or None):
                return False

        now = _now_iso()
        self.conn.execute(
            """
            INSERT INTO price_observations (listing_id, price_cents, currency, observed_at, origin, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (listing_id, price_cents, currency, observed_at, origin, now),
        )
        event_key = _compute_price_event_key(listing_id, observed_at, price_cents, currency, origin)
        prev_cents = int(latest["price_cents"]) if latest is not None else None
        prev_curr = latest["currency"] if latest is not None else None
        self.conn.execute(
            """
            INSERT OR IGNORE INTO price_events (
                event_key, listing_id, previous_price_cents, previous_currency,
                price_cents, currency, observed_at, origin, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (event_key, listing_id, prev_cents, prev_curr, price_cents, currency, observed_at, origin, now),
        )
        return latest is not None

    def upsert_listing(
        self,
        item: ListingInput,
        *,
        captured_at_override: Optional[str] = None,
    ) -> tuple[int, str, bool, Optional[str]]:
        """Insert or merge a listing.

        Returns (listing_id, outcome, price_changed, warning) where outcome is
        'inserted', 'updated', or 'duplicate'.
        """
        seen_at = normalize_date(item.seen_at) or today_iso()
        data_kind = item.data_kind if item.data_kind in VALID_DATA_KINDS else "observed"
        captured_at = captured_at_override or item.captured_at or _now_iso()
        dedupe_key, fallback_key = compute_dedupe_keys(
            item.canonical_url, item.source, item.title, item.coarse_area
        )
        existing, match_warn = self._find_existing_for_upsert(item, dedupe_key, fallback_key)
        now = _now_iso()

        if existing is None:
            cur = self.conn.execute(
                """
                INSERT INTO listings (
                    dedupe_key, fallback_key, title, source, url, canonical_url,
                    price_cents, currency, coarse_area, listed_at,
                    first_seen_at, last_seen_at, status, favorite, notes,
                    data_kind, distance_value, distance_unit, delivery_option,
                    watchlist_id, captured_at, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dedupe_key,
                    fallback_key,
                    item.title,
                    item.source,
                    item.url,
                    item.canonical_url,
                    item.price_cents,
                    item.currency,
                    item.coarse_area,
                    item.listed_at,
                    seen_at,
                    seen_at,
                    normalize_status(item.status),
                    1 if item.favorite else 0,
                    item.notes,
                    data_kind,
                    item.distance_value,
                    item.distance_unit,
                    item.delivery_option,
                    item.watchlist_id,
                    captured_at,
                    now,
                    now,
                ),
            )
            listing_id = int(cur.lastrowid)
            if item.price_cents is not None:
                self._record_price_observation(listing_id, item.price_cents, item.currency, seen_at, item.origin)
            self._commit_write()
            return listing_id, "inserted", False, match_warn

        listing_id = int(existing["id"])
        updates: dict[str, Any] = {}
        changed_meaningfully = False
        price_changed = False

        if item.canonical_url and not existing["canonical_url"]:
            updates["url"] = item.url
            updates["canonical_url"] = item.canonical_url
            updates["dedupe_key"] = dedupe_key
            changed_meaningfully = True

        for field in ("source", "coarse_area", "listed_at", "delivery_option"):
            new_val = getattr(item, field)
            if new_val and not existing[field]:
                updates[field] = new_val
                changed_meaningfully = True

        if item.distance_value is not None and existing["distance_value"] is None:
            updates["distance_value"] = item.distance_value
            updates["distance_unit"] = item.distance_unit
            changed_meaningfully = True

        if item.watchlist_id is not None and existing["watchlist_id"] is None:
            updates["watchlist_id"] = item.watchlist_id

        # If a user manually captures/observes an item, mark it observed.
        if data_kind == "observed" and existing["data_kind"] != "observed":
            updates["data_kind"] = "observed"
            changed_meaningfully = True

        merged_source = updates.get("source", existing["source"])
        merged_area = updates.get("coarse_area", existing["coarse_area"])
        _, new_fallback = compute_dedupe_keys(None, merged_source, existing["title"], merged_area)
        if new_fallback != existing["fallback_key"]:
            updates["fallback_key"] = new_fallback

        if item.notes and not (existing["notes"] or "").strip():
            updates["notes"] = item.notes
            changed_meaningfully = True

        if seen_at > existing["last_seen_at"]:
            updates["last_seen_at"] = seen_at
        if seen_at < existing["first_seen_at"]:
            updates["first_seen_at"] = seen_at

        # Always refresh captured_at timestamp on explicit user capture (observed data).
        if data_kind == "observed" and item.origin in {"paste", "facebook_manual", "csv", "manual"}:
            updates["captured_at"] = captured_at

        if item.price_cents is not None:
            price_changed = self._record_price_observation(
                listing_id, item.price_cents, item.currency, seen_at, item.origin
            )
            if existing["price_cents"] is None or price_changed:
                updates["price_cents"] = item.price_cents
                updates["currency"] = item.currency
                changed_meaningfully = True
            elif not existing["currency"] and item.currency:
                updates["currency"] = item.currency
                changed_meaningfully = True
        elif item.currency and not existing["currency"]:
            updates["currency"] = item.currency
            changed_meaningfully = True

        if updates:
            updates["updated_at"] = now
            assignments = ", ".join(f"{col} = ?" for col in updates)
            params = list(updates.values()) + [listing_id]
            self.conn.execute(f"UPDATE listings SET {assignments} WHERE id = ?", params)
            self._commit_write()

        outcome = "updated" if changed_meaningfully else "duplicate"
        return listing_id, outcome, price_changed, match_warn

    def import_batch(
        self,
        items: list[ListingInput],
        *,
        record_source_status: bool = True,
        captured_at: Optional[str] = None,
    ) -> ImportSummary:
        summary = ImportSummary()
        per_source_counts: dict[str, int] = {}
        capture_ts = captured_at or _now_iso()

        for item in items:
            effective_capture = captured_at if (captured_at is not None and item.data_kind == "observed") else None
            listing_id, outcome, price_changed, warn = self.upsert_listing(
                item,
                captured_at_override=effective_capture,
            )
            summary.listing_ids.append(listing_id)
            if outcome == "inserted":
                summary.inserted += 1
            elif outcome == "updated":
                summary.updated += 1
            else:
                summary.duplicates += 1
            if price_changed:
                summary.price_changes += 1
            if warn:
                summary.warnings.append(warn)
            if item.source:
                per_source_counts[item.source] = per_source_counts.get(item.source, 0) + 1

        if record_source_status:
            for src, count in per_source_counts.items():
                if src in MANUAL_ONLY_SOURCES:
                    self.record_source_capture(
                        src,
                        item_count=count,
                        integration_mode="manual-only",
                        notes="Manual share/paste/import only (observed); no auto-polling, login, or scraping.",
                        captured_at=capture_ts,
                    )
                elif any(it.source == src and it.data_kind == "synthetic" for it in items):
                    continue
                else:
                    self.record_source_capture(
                        src,
                        item_count=count,
                        integration_mode="local-import",
                        notes="Local CSV or pasted import (observed).",
                        captured_at=capture_ts,
                    )

        return summary

    def record_source_capture(
        self,
        source: str,
        *,
        item_count: int = 0,
        integration_mode: str = "manual-only",
        notes: str = "",
        captured_at: Optional[str] = None,
    ) -> None:
        ts = captured_at or _now_iso()
        status = "manual" if integration_mode == "manual-only" else "ok"
        self.conn.execute(
            """
            INSERT INTO source_sync_status (
                source, integration_mode, last_attempt_at, last_success_at,
                last_status, last_error, consecutive_failures, next_retry_at,
                stale_after_minutes, last_item_count, notes, updated_at
            )
            VALUES (?, ?, ?, ?, ?, NULL, 0, NULL, 1440, ?, ?, ?)
            ON CONFLICT(source) DO UPDATE SET
                integration_mode = excluded.integration_mode,
                last_attempt_at = excluded.last_attempt_at,
                last_success_at = excluded.last_success_at,
                last_status = excluded.last_status,
                last_error = NULL,
                consecutive_failures = 0,
                next_retry_at = NULL,
                last_item_count = excluded.last_item_count,
                notes = CASE WHEN excluded.notes != '' THEN excluded.notes ELSE source_sync_status.notes END,
                updated_at = excluded.updated_at
            """,
            (source, integration_mode, ts, ts, status, item_count, notes, ts),
        )
        self._commit_write()

    def record_source_sync_outcome(
        self,
        source: str,
        *,
        integration_mode: str,
        ok: bool,
        attempted_at: str,
        item_count: int = 0,
        error: Optional[str] = None,
        consecutive_failures: int = 0,
        next_retry_at: Optional[str] = None,
        stale_after_minutes: int = 1440,
        notes: str = "",
    ) -> None:
        existing = self.conn.execute(
            "SELECT last_success_at, stale_after_minutes, notes FROM source_sync_status WHERE source = ?",
            (source,),
        ).fetchone()
        last_success = attempted_at if ok else (existing["last_success_at"] if existing else None)
        merged_stale = existing["stale_after_minutes"] if existing else stale_after_minutes
        merged_notes = notes or (existing["notes"] if existing else "")
        self.conn.execute(
            """
            INSERT INTO source_sync_status (
                source, integration_mode, last_attempt_at, last_success_at,
                last_status, last_error, consecutive_failures, next_retry_at,
                stale_after_minutes, last_item_count, notes, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source) DO UPDATE SET
                integration_mode = excluded.integration_mode,
                last_attempt_at = excluded.last_attempt_at,
                last_success_at = excluded.last_success_at,
                last_status = excluded.last_status,
                last_error = excluded.last_error,
                consecutive_failures = excluded.consecutive_failures,
                next_retry_at = excluded.next_retry_at,
                last_item_count = excluded.last_item_count,
                notes = excluded.notes,
                updated_at = excluded.updated_at
            """,
            (
                source,
                integration_mode,
                attempted_at,
                last_success,
                "ok" if ok else "error",
                None if ok else (error or "unknown error"),
                0 if ok else consecutive_failures,
                None if ok else next_retry_at,
                merged_stale,
                item_count,
                merged_notes,
                attempted_at,
            ),
        )
        self._commit_write()

    def list_source_statuses(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM source_sync_status ORDER BY lower(source) ASC"
        ).fetchall()
        by_source = {r["source"]: dict(r) for r in rows}

        # Ensure every source present in listings appears in freshness reporting.
        listing_sources = self.conn.execute(
            """
            SELECT source, COUNT(*) AS cnt, MAX(data_kind) AS sample_kind
            FROM listings
            WHERE source IS NOT NULL
            GROUP BY source
            """
        ).fetchall()
        for row in listing_sources:
            src = row["source"]
            if src not in by_source:
                mode = (
                    "manual-only"
                    if src in MANUAL_ONLY_SOURCES
                    else ("synthetic-provider" if row["sample_kind"] == "synthetic" else "local-import")
                )
                by_source[src] = {
                    "source": src,
                    "integration_mode": mode,
                    "last_attempt_at": None,
                    "last_success_at": None,
                    "last_status": "never",
                    "last_error": None,
                    "consecutive_failures": 0,
                    "next_retry_at": None,
                    "stale_after_minutes": 1440,
                    "last_item_count": int(row["cnt"]),
                    "notes": "No recorded sync yet.",
                    "updated_at": None,
                }
        return [by_source[k] for k in sorted(by_source)]

    def list_price_events(self, listing_id: Optional[int] = None) -> list[dict[str, Any]]:
        if listing_id is not None:
            rows = self.conn.execute(
                "SELECT * FROM price_events WHERE listing_id = ? ORDER BY observed_at ASC, id ASC",
                (listing_id,),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM price_events ORDER BY observed_at ASC, id ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    # --- Watchlists (saved named regions with editable ZIP/radius/keywords/price cap; no GPS) ---

    def _validate_watchlist_payload(self, data: dict[str, Any], *, partial: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if "name" in data or not partial:
            name = normalize_text(str(data.get("name") or ""))
            if not name:
                raise ValueError("Watchlist name is required.")
            out["name"] = name

        if "region_label" in data:
            out["region_label"] = normalize_text(str(data.get("region_label") or "")) or ""

        if "country" in data:
            raw_c = normalize_text(str(data.get("country") or ""))
            if raw_c:
                cc = raw_c.upper()
                if not re.fullmatch(r"[A-Z]{2}", cc):
                    raise ValueError(f"Invalid country code {raw_c!r}; expected 2-letter ISO code (e.g. US, CA).")
                out["country"] = cc
            else:
                out["country"] = None

        if "postal_code" in data:
            raw_p = str(data.get("postal_code") or "").strip()
            if not raw_p:
                out["postal_code"] = None
            else:
                norm_p = normalize_postal_code(raw_p)
                if not norm_p:
                    raise ValueError(f"Invalid postal/ZIP code {raw_p!r}.")
                out["postal_code"] = norm_p

        if "radius" in data:
            raw_r = data.get("radius")
            if raw_r is None or str(raw_r).strip() == "":
                out["radius"] = None
            else:
                try:
                    val = float(raw_r)
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"Invalid radius {raw_r!r}.") from exc
                if val <= 0 or val > 500:
                    raise ValueError("Radius must be greater than 0 and at most 500.")
                out["radius"] = round(val, 2)

        if "radius_unit" in data:
            unit = str(data.get("radius_unit") or "mi").strip().lower()
            if unit not in VALID_RADIUS_UNITS:
                raise ValueError(f"Invalid radius unit {unit!r}; expected 'mi' or 'km'.")
            out["radius_unit"] = unit

        if "keywords" in data:
            out["keywords"] = normalize_text(str(data.get("keywords") or "")) or ""

        if "max_price" in data or "max_price_cents" in data:
            if "max_price_cents" in data:
                raw_cents = data.get("max_price_cents")
                out["max_price_cents"] = None if raw_cents in (None, "") else int(raw_cents)
            else:
                raw_mp = str(data.get("max_price") or "").strip()
                if not raw_mp:
                    out["max_price_cents"] = None
                else:
                    cents, parsed_curr, warn = parse_price(raw_mp, str(data.get("currency") or "") or None)
                    if warn and cents is None:
                        raise ValueError(warn)
                    out["max_price_cents"] = cents
                    if parsed_curr and "currency" not in data:
                        out["currency"] = parsed_curr

        if "currency" in data:
            raw_curr = normalize_text(str(data.get("currency") or ""))
            if raw_curr:
                curr = raw_curr.upper()
                if not re.fullmatch(r"[A-Z]{3}", curr):
                    raise ValueError(f"Invalid currency code {raw_curr!r}; expected 3-letter ISO code.")
                out["currency"] = curr
            else:
                out["currency"] = None

        if "source_filter" in data:
            raw_sf = normalize_text(str(data.get("source_filter") or ""))
            out["source_filter"] = normalize_source(raw_sf) if raw_sf else None

        if "refresh_interval_minutes" in data:
            raw_ri = data.get("refresh_interval_minutes")
            try:
                mins = int(raw_ri)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid refresh interval {raw_ri!r}.") from exc
            if mins < 15 or mins > 10080:
                raise ValueError("Refresh interval must be between 15 and 10080 minutes.")
            out["refresh_interval_minutes"] = mins

        if "enabled" in data:
            out["enabled"] = 1 if bool(data.get("enabled")) else 0

        return out

    def _hydrate_watchlist(self, row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["enabled"] = bool(item["enabled"])
        item["max_price_display"] = (
            format_price(item["max_price_cents"], item["currency"])
            if item["max_price_cents"] is not None
            else None
        )
        return item

    def create_watchlist(self, data: dict[str, Any]) -> dict[str, Any]:
        fields = self._validate_watchlist_payload(data, partial=False)
        now = _now_iso()
        cols = {
            "name": fields["name"],
            "region_label": fields.get("region_label", ""),
            "country": fields.get("country"),
            "postal_code": fields.get("postal_code"),
            "radius": fields.get("radius"),
            "radius_unit": fields.get("radius_unit", "mi"),
            "keywords": fields.get("keywords", ""),
            "max_price_cents": fields.get("max_price_cents"),
            "currency": fields.get("currency"),
            "source_filter": fields.get("source_filter"),
            "refresh_interval_minutes": fields.get("refresh_interval_minutes", 60),
            "enabled": fields.get("enabled", 1),
            "created_at": now,
            "updated_at": now,
        }
        try:
            cur = self.conn.execute(
                f"INSERT INTO watchlists ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
                list(cols.values()),
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"Watchlist named {fields['name']!r} already exists.") from exc
        self._commit_write()
        return self.get_watchlist(int(cur.lastrowid))  # type: ignore[return-value]

    def get_watchlist(self, watchlist_id: int) -> Optional[dict[str, Any]]:
        row = self.conn.execute("SELECT * FROM watchlists WHERE id = ?", (watchlist_id,)).fetchone()
        return self._hydrate_watchlist(row) if row else None

    def list_watchlists(self, *, enabled_only: bool = False) -> list[dict[str, Any]]:
        where = "WHERE enabled = 1" if enabled_only else ""
        rows = self.conn.execute(
            f"SELECT * FROM watchlists {where} ORDER BY lower(region_label) ASC, lower(name) ASC, id ASC"
        ).fetchall()
        return [self._hydrate_watchlist(r) for r in rows]

    def update_watchlist(self, watchlist_id: int, patch: dict[str, Any]) -> Optional[dict[str, Any]]:
        existing = self.conn.execute("SELECT * FROM watchlists WHERE id = ?", (watchlist_id,)).fetchone()
        if existing is None:
            return None
        fields = self._validate_watchlist_payload(patch, partial=True)
        if not fields:
            return self._hydrate_watchlist(existing)
        fields["updated_at"] = _now_iso()
        assignments = ", ".join(f"{col} = ?" for col in fields)
        try:
            self.conn.execute(
                f"UPDATE watchlists SET {assignments} WHERE id = ?",
                list(fields.values()) + [watchlist_id],
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError("Another watchlist already uses that name.") from exc
        self.conn.commit()
        return self.get_watchlist(watchlist_id)

    def delete_watchlist(self, watchlist_id: int) -> bool:
        cur = self.conn.execute("DELETE FROM watchlists WHERE id = ?", (watchlist_id,))
        self.conn.commit()
        return cur.rowcount > 0

    def evaluate_watchlist_match(self, listing: dict[str, Any], watchlist: dict[str, Any]) -> Optional[dict[str, Any]]:
        """Return match metadata if a listing matches a watchlist's keywords/source/price cap.

        Never invents a distance: returns distance_status in
        {'within_radius', 'outside_radius', 'distance_unknown', 'no_radius'}.
        """
        if watchlist.get("source_filter") and (listing.get("source") or "").lower() != watchlist["source_filter"].lower():
            return None

        keywords = _parse_keywords(watchlist.get("keywords") or "")
        if keywords:
            haystack = f"{listing.get('title') or ''} {listing.get('notes') or ''}".lower()
            if not any(kw in haystack for kw in keywords):
                return None

        price_status = "ok"
        max_cents = watchlist.get("max_price_cents")
        if max_cents is not None:
            lp = listing.get("price_cents")
            lc = listing.get("currency")
            wc = watchlist.get("currency")
            if lp is None:
                price_status = "price_unknown"
            elif wc and lc and wc != lc:
                price_status = "currency_mismatch"
            elif wc and not lc and lp != 0:
                price_status = "currency_unknown"
            elif lp > max_cents:
                return None

        dist_val = listing.get("distance_value")
        dist_unit = listing.get("distance_unit")
        wl_radius = watchlist.get("radius")
        wl_unit = watchlist.get("radius_unit") or "mi"
        if wl_radius is None:
            distance_status = "no_radius"
        elif dist_val is None or not dist_unit:
            distance_status = "distance_unknown"
        else:
            converted = convert_distance(float(dist_val), dist_unit, wl_unit)
            distance_status = "within_radius" if converted <= float(wl_radius) else "outside_radius"

        return {
            "watchlist_id": watchlist["id"],
            "watchlist_name": watchlist["name"],
            "region_label": watchlist.get("region_label") or "",
            "postal_code": watchlist.get("postal_code"),
            "radius": wl_radius,
            "radius_unit": wl_unit,
            "distance_status": distance_status,
            "price_status": price_status,
        }

    # --- Listing CRUD & queries ---

    def update_listing(self, listing_id: int, patch: dict[str, Any]) -> Optional[dict[str, Any]]:
        existing = self.conn.execute("SELECT * FROM listings WHERE id = ?", (listing_id,)).fetchone()
        if existing is None:
            return None

        updates: dict[str, Any] = {}
        if "title" in patch:
            title = normalize_text(str(patch["title"])) if patch["title"] is not None else None
            if not title:
                raise ValueError("Title cannot be empty.")
            updates["title"] = title

        if "source" in patch:
            updates["source"] = normalize_source(patch["source"]) if patch["source"] is not None else None

        if "url" in patch:
            raw_url = str(patch["url"]) if patch["url"] is not None else ""
            if raw_url.strip() == "":
                updates["url"] = None
                updates["canonical_url"] = None
            else:
                clean_url, canonical_url, url_warn = canonicalize_url(raw_url)
                if url_warn:
                    raise ValueError(url_warn)
                updates["url"] = clean_url
                updates["canonical_url"] = canonical_url

        if "coarse_area" in patch:
            updates["coarse_area"] = normalize_text(patch["coarse_area"]) if patch["coarse_area"] is not None else None

        if "listed_at" in patch:
            raw_listed = str(patch["listed_at"]) if patch["listed_at"] is not None else ""
            if raw_listed.strip() == "":
                updates["listed_at"] = None
            else:
                parsed = normalize_date(raw_listed)
                if not parsed:
                    raise ValueError(f"Invalid listing date: {raw_listed!r} (expected YYYY-MM-DD).")
                updates["listed_at"] = parsed

        if "status" in patch:
            raw_status = str(patch["status"]).strip().lower()
            if raw_status not in VALID_STATUSES:
                raise ValueError(f"Invalid status {raw_status!r}; expected one of {', '.join(VALID_STATUSES)}.")
            updates["status"] = raw_status

        if "favorite" in patch:
            updates["favorite"] = 1 if bool(patch["favorite"]) else 0

        if "notes" in patch:
            updates["notes"] = "" if patch["notes"] is None else str(patch["notes"]).strip()

        price_touched = "price" in patch or "currency" in patch
        if price_touched:
            raw_price = "" if patch.get("price") is None else str(patch["price"])
            raw_currency = patch["currency"] if "currency" in patch else existing["currency"]
            if "price" in patch and raw_price.strip() == "":
                updates["price_cents"] = None
                if "currency" in patch:
                    updates["currency"] = normalize_text(str(raw_currency)).upper() if raw_currency else None
            elif "price" in patch:
                cents, curr, warn = parse_price(raw_price, str(raw_currency) if raw_currency else None)
                if warn and cents is None:
                    raise ValueError(warn)
                updates["price_cents"] = cents
                updates["currency"] = curr
                if cents is not None:
                    self._record_price_observation(listing_id, cents, curr, today_iso(), "manual")
            else:
                curr = normalize_text(str(raw_currency)).upper() if raw_currency else None
                updates["currency"] = curr
                if existing["price_cents"] is not None:
                    self._record_price_observation(listing_id, int(existing["price_cents"]), curr, today_iso(), "manual")

        merged_title = updates.get("title", existing["title"])
        merged_source = updates.get("source", existing["source"])
        merged_area = updates.get("coarse_area", existing["coarse_area"])
        merged_canonical = updates.get("canonical_url", existing["canonical_url"])
        new_dedupe, new_fallback = compute_dedupe_keys(merged_canonical, merged_source, merged_title, merged_area)
        if new_dedupe != existing["dedupe_key"]:
            collision = self.conn.execute(
                "SELECT id FROM listings WHERE dedupe_key = ? AND id != ?",
                (new_dedupe, listing_id),
            ).fetchone()
            if collision:
                raise ValueError("Another listing already has that source link or matching key.")
            updates["dedupe_key"] = new_dedupe
        if new_fallback != existing["fallback_key"]:
            updates["fallback_key"] = new_fallback

        if updates:
            updates["updated_at"] = _now_iso()
            assignments = ", ".join(f"{col} = ?" for col in updates)
            self.conn.execute(f"UPDATE listings SET {assignments} WHERE id = ?", list(updates.values()) + [listing_id])
            self.conn.commit()

        return self.get_listing(listing_id)

    def delete_listing(self, listing_id: int) -> bool:
        cur = self.conn.execute("DELETE FROM listings WHERE id = ?", (listing_id,))
        self.conn.commit()
        return cur.rowcount > 0

    def get_price_history(self, listing_id: int) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT id, listing_id, price_cents, currency, observed_at, origin, created_at
            FROM price_observations
            WHERE listing_id = ?
            ORDER BY observed_at ASC, id ASC
            """,
            (listing_id,),
        ).fetchall()
        return [
            {
                "id": r["id"],
                "listing_id": r["listing_id"],
                "price_cents": r["price_cents"],
                "currency": r["currency"],
                "price_display": format_price(r["price_cents"], r["currency"]),
                "observed_at": r["observed_at"],
                "origin": r["origin"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def _hydrate_listing(
        self,
        row: sqlite3.Row,
        active_watchlists: Optional[list[dict[str, Any]]] = None,
    ) -> dict[str, Any]:
        item = dict(row)
        item["favorite"] = bool(item["favorite"])
        history = self.get_price_history(int(item["id"]))
        item["price_history"] = history
        item["price_display"] = format_price(item["price_cents"], item["currency"])
        item["distance_display"] = format_distance(item.get("distance_value"), item.get("distance_unit"))
        item["unknowns"] = compute_unknowns(item)
        if len(history) >= 2:
            prev = history[-2]
            curr = history[-1]
            item["previous_price_cents"] = prev["price_cents"]
            item["previous_currency"] = prev["currency"]
            item["previous_price_display"] = prev["price_display"]
            if (prev["currency"] or None) == (curr["currency"] or None):
                item["price_delta_cents"] = curr["price_cents"] - prev["price_cents"]
            else:
                item["price_delta_cents"] = None
        else:
            item["previous_price_cents"] = None
            item["previous_currency"] = None
            item["previous_price_display"] = None
            item["price_delta_cents"] = None

        wls = active_watchlists if active_watchlists is not None else self.list_watchlists(enabled_only=True)
        matches = []
        for wl in wls:
            m = self.evaluate_watchlist_match(item, wl)
            if m is not None:
                matches.append(m)
        item["watchlist_matches"] = matches
        return item

    def get_listing(self, listing_id: int) -> Optional[dict[str, Any]]:
        row = self.conn.execute("SELECT * FROM listings WHERE id = ?", (listing_id,)).fetchone()
        return self._hydrate_listing(row) if row else None

    def list_listings(
        self,
        *,
        query: Optional[str] = None,
        status: Optional[str] = None,
        source: Optional[str] = None,
        area: Optional[str] = None,
        favorites_only: bool = False,
        include_archived: bool = True,
        sort: str = "recent",
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []

        if query and query.strip():
            like = f"%{query.strip().lower()}%"
            clauses.append(
                "(lower(title) LIKE ? OR lower(COALESCE(notes, '')) LIKE ? OR lower(COALESCE(coarse_area, '')) LIKE ? OR lower(COALESCE(source, '')) LIKE ?)"
            )
            params.extend([like, like, like, like])

        if status and status.strip().lower() != "all":
            clauses.append("status = ?")
            params.append(status.strip().lower())
        elif not include_archived:
            clauses.append("status != 'archived'")

        if source and source.strip().lower() != "all":
            if source.strip().lower() == "__unknown__":
                clauses.append("source IS NULL")
            else:
                clauses.append("lower(COALESCE(source, '')) = ?")
                params.append(source.strip().lower())

        if area and area.strip():
            clauses.append("lower(COALESCE(coarse_area, '')) LIKE ?")
            params.append(f"%{area.strip().lower()}%")

        if favorites_only:
            clauses.append("favorite = 1")

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        order_map = {
            "recent": "last_seen_at DESC, id DESC",
            "newest_listed": "COALESCE(listed_at, '') DESC, last_seen_at DESC, id DESC",
            "price_asc": "CASE WHEN price_cents IS NULL THEN 1 ELSE 0 END, price_cents ASC, id DESC",
            "price_desc": "CASE WHEN price_cents IS NULL THEN 1 ELSE 0 END, price_cents DESC, id DESC",
            "title": "lower(title) ASC, id ASC",
            "favorites": "favorite DESC, last_seen_at DESC, id DESC",
        }
        order_sql = order_map.get(sort, order_map["recent"])
        rows = self.conn.execute(f"SELECT * FROM listings {where_sql} ORDER BY {order_sql}", params).fetchall()
        active_wls = self.list_watchlists(enabled_only=True)
        return [self._hydrate_listing(r, active_wls) for r in rows]

    def list_facets(self) -> dict[str, Any]:
        sources = [
            r[0]
            for r in self.conn.execute(
                "SELECT DISTINCT source FROM listings WHERE source IS NOT NULL ORDER BY lower(source) ASC"
            ).fetchall()
        ]
        areas = [
            r[0]
            for r in self.conn.execute(
                "SELECT DISTINCT coarse_area FROM listings WHERE coarse_area IS NOT NULL ORDER BY lower(coarse_area) ASC"
            ).fetchall()
        ]
        total = self.conn.execute("SELECT COUNT(*) FROM listings").fetchone()[0]
        favorites = self.conn.execute("SELECT COUNT(*) FROM listings WHERE favorite = 1").fetchone()[0]
        watching = self.conn.execute("SELECT COUNT(*) FROM listings WHERE status = 'watching'").fetchone()[0]
        wl_count = self.conn.execute("SELECT COUNT(*) FROM watchlists WHERE enabled = 1").fetchone()[0]
        return {
            "sources": sources,
            "areas": areas,
            "statuses": list(VALID_STATUSES),
            "counts": {
                "total": total,
                "favorites": favorites,
                "watching": watching,
                "watchlists": wl_count,
            },
        }
