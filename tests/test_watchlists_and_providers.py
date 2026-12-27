"""Tests for ZIP-based watchlists, Facebook manual-only capture, eBay fake, retry/backoff, and freshness."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from marketplace_tracker.db import TrackerDB
from marketplace_tracker.digest import generate_digest, render_digest_markdown
from marketplace_tracker.parser import parse_distance, parse_pasted_listings
from marketplace_tracker.providers import (
    DELIVERY_LOCAL_PICKUP,
    DisabledLiveEbayBrowseProvider,
    EbayLocalPickupFilter,
    LocalPickupQuery,
    RetryPolicy,
    SyntheticEbayBrowseProvider,
    build_refresh_plan,
    compute_source_freshness,
    run_provider_refresh,
)
from marketplace_tracker.server import create_server

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FIXTURES = PROJECT_ROOT / "fixtures"


class WatchlistsAndProvidersTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = TrackerDB(":memory:")

    def tearDown(self) -> None:
        self.db.close()

    def test_parse_distance_never_invents_missing_unit(self) -> None:
        self.assertEqual(parse_distance("8.5 mi"), (8.5, "mi", None))
        self.assertEqual(parse_distance("12", "km"), (12.0, "km", None))
        val, unit, warn = parse_distance("12")
        self.assertIsNone(val)
        self.assertIsNone(unit)
        self.assertIsNotNone(warn)

    def test_watchlist_crud_and_named_regions_no_gps(self) -> None:
        wl1 = self.db.create_watchlist(
            {
                "name": "North Coffee",
                "region_label": "North Synthetic Region",
                "country": "US",
                "postal_code": "00010",
                "radius": 20,
                "radius_unit": "mi",
                "keywords": "grinder, espresso",
                "max_price": 200,
                "currency": "USD",
                "refresh_interval_minutes": 60,
            }
        )
        wl2 = self.db.create_watchlist(
            {
                "name": "Coastal Bikes",
                "region_label": "Coastal Synthetic Region",
                "country": "US",
                "postal_code": "00020",
                "radius": 30,
                "radius_unit": "mi",
                "keywords": "bike",
                "max_price": 650,
                "currency": "USD",
            }
        )
        self.assertEqual(wl1["postal_code"], "00010")
        self.assertEqual(wl2["region_label"], "Coastal Synthetic Region")

        updated = self.db.update_watchlist(wl1["id"], {"postal_code": "00015", "radius": 25, "max_price": 180})
        assert updated is not None
        self.assertEqual(updated["postal_code"], "00015")
        self.assertEqual(updated["radius"], 25.0)
        self.assertEqual(updated["max_price_cents"], 18000)

        with self.assertRaises(ValueError):
            self.db.create_watchlist({"name": "Bad Radius", "radius": 0})
        with self.assertRaises(ValueError):
            self.db.create_watchlist({"name": "Bad Country", "country": "USA"})

        self.assertTrue(self.db.delete_watchlist(wl2["id"]))
        self.assertEqual(len(self.db.list_watchlists()), 1)

    def test_ebay_local_pickup_filter_contract_and_disabled_live_provider(self) -> None:
        q = LocalPickupQuery(
            country="US",
            postal_code="00010",
            radius=20,
            radius_unit="mi",
            delivery_option=DELIVERY_LOCAL_PICKUP,
            keywords="espresso grinder",
        )
        flt = EbayLocalPickupFilter.from_query(q)
        self.assertEqual(
            flt.build_filter_string(),
            "pickupCountry:US,pickupPostalCode:00010,pickupRadius:20,pickupRadiusUnit:mi,"
            "deliveryOptions:{SELLER_ARRANGED_LOCAL_PICKUP}",
        )
        preview = flt.build_request_preview(q.keywords)
        self.assertTrue(preview.startswith("DRY-RUN /buy/browse/v1/item_summary/search?"))

        with self.assertRaises(ValueError):
            EbayLocalPickupFilter("US", "", 20, "mi")
        with self.assertRaises(ValueError):
            EbayLocalPickupFilter("US", "00010", 20, "yards")
        with self.assertRaises(ValueError):
            EbayLocalPickupFilter("US", "00010", 20, "mi", "SHIPPING")

        with self.assertRaises(NotImplementedError):
            DisabledLiveEbayBrowseProvider().fetch(q)

    def test_synthetic_ebay_refresh_idempotent_price_events_and_nearby_digest(self) -> None:
        wl_n = self.db.create_watchlist(
            {
                "name": "North Coffee Gear",
                "region_label": "North Synthetic Region",
                "country": "US",
                "postal_code": "00010",
                "radius": 20,
                "radius_unit": "mi",
                "keywords": "grinder, espresso, kettle",
                "max_price": 200,
                "currency": "USD",
            }
        )
        q_n = LocalPickupQuery(
            country="US", postal_code="00010", radius=20, radius_unit="mi", keywords="grinder"
        )
        t0 = datetime(2026, 12, 26, 12, 0, 0, tzinfo=timezone.utc)
        r1 = run_provider_refresh(
            self.db, SyntheticEbayBrowseProvider(snapshot="initial"), q_n, watchlist_id=wl_n["id"], now=t0
        )
        self.assertTrue(r1["ok"])
        self.assertTrue(r1["is_synthetic"])
        self.assertEqual(r1["summary"]["inserted"], 2)  # grinder (6.4 mi) + kettle (distance unknown)

        # Replay initial -> idempotent (no duplicate price events)
        r1_dup = run_provider_refresh(
            self.db, SyntheticEbayBrowseProvider(snapshot="initial"), q_n, watchlist_id=wl_n["id"], now=t0
        )
        self.assertEqual(r1_dup["summary"]["inserted"], 0)
        self.assertEqual(r1_dup["summary"]["duplicates"], 2)
        self.assertEqual(len(self.db.list_price_events()), 2)

        # Update snapshot -> price drop on grinder + new lever
        t1 = t0 + timedelta(hours=1)
        r2 = run_provider_refresh(
            self.db, SyntheticEbayBrowseProvider(snapshot="update"), q_n, watchlist_id=wl_n["id"], now=t1
        )
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["summary"]["price_changes"], 1)
        self.assertEqual(r2["summary"]["inserted"], 1)
        self.assertEqual(len(self.db.list_price_events()), 4)

        # Replay update -> still 4 events (idempotent!)
        run_provider_refresh(
            self.db, SyntheticEbayBrowseProvider(snapshot="update"), q_n, watchlist_id=wl_n["id"], now=t1
        )
        self.assertEqual(len(self.db.list_price_events()), 4)

        # Digest checks: confirmed nearby, distance unknown never invented, price drops separated
        digest = generate_digest(self.db, since="2026-12-20", now=t1)
        confirmed_titles = {x["title"] for x in digest["new_nearby"]["confirmed"]}
        unknown_titles = {x["title"] for x in digest["new_nearby"]["distance_unknown"]}
        self.assertIn("Synthetic Single-Dose Espresso Grinder", confirmed_titles)
        self.assertIn("Synthetic Manual Espresso Lever", confirmed_titles)
        self.assertIn("Synthetic Electric Gooseneck Kettle", unknown_titles)
        self.assertEqual(len(digest["price_drops"]), 1)
        self.assertEqual(digest["price_drops"][0]["title"], "Synthetic Single-Dose Espresso Grinder")
        md = render_digest_markdown(digest)
        self.assertIn("## New Nearby", md)
        self.assertIn("## Price Drops", md)
        self.assertIn("## Source Freshness", md)
        self.assertIn("[SYNTHETIC]", md)

        # 48h later -> source must clearly report stale (never hidden!)
        stale_digest = generate_digest(self.db, since="2026-12-20", now=t1 + timedelta(hours=48))
        ebay_status = [s for s in stale_digest["source_freshness"] if s["source"] == "ebay-browse-synthetic"][0]
        self.assertEqual(ebay_status["freshness"], "stale")
        self.assertTrue(ebay_status["is_stale"])

    def test_retry_backoff_and_error_freshness_tracking(self) -> None:
        q = LocalPickupQuery(country="US", postal_code="00010", radius=20, radius_unit="mi")
        policy = RetryPolicy(max_attempts=3, base_delay_seconds=30, max_delay_seconds=90)
        t0 = datetime(2026, 12, 26, 10, 0, 0, tzinfo=timezone.utc)

        # 2 transient failures -> succeeds on attempt 3
        sleeps: list[int] = []
        ok_res = run_provider_refresh(
            self.db,
            SyntheticEbayBrowseProvider(snapshot="initial", simulate_failures=2),
            q,
            retry_policy=policy,
            now=t0,
            sleep_fn=sleeps.append,
        )
        self.assertTrue(ok_res["ok"])
        self.assertEqual(ok_res["attempts"], 3)
        self.assertEqual(sleeps, [30, 60])

        # Persistent failure -> exhausts retries, records error + next_retry_at
        fail_res = run_provider_refresh(
            self.db,
            SyntheticEbayBrowseProvider(snapshot="initial", simulate_failures=5),
            q,
            retry_policy=policy,
            now=t0 + timedelta(minutes=5),
        )
        self.assertFalse(fail_res["ok"])
        self.assertEqual(fail_res["attempts"], 3)
        self.assertEqual(fail_res["consecutive_failures"], 1)
        self.assertIsNotNone(fail_res["next_retry_at"])

        status = compute_source_freshness(
            [s for s in self.db.list_source_statuses() if s["source"] == "ebay-browse-synthetic"][0],
            now=t0 + timedelta(minutes=5),
        )
        self.assertEqual(status["freshness"], "error")
        self.assertTrue(status["is_stale"])

        # Refresh plan respects backoff_wait
        wl = self.db.create_watchlist(
            {
                "name": "North",
                "country": "US",
                "postal_code": "00010",
                "radius": 20,
                "source_filter": "ebay-browse-synthetic",
            }
        )
        plan = build_refresh_plan([wl], self.db.list_source_statuses(), now=t0 + timedelta(minutes=5))
        self.assertEqual(plan[0]["action"], "backoff_wait")

    def test_facebook_manual_only_observed_and_never_scheduled(self) -> None:
        text = (FIXTURES / "sample_facebook_manual.txt").read_text(encoding="utf-8-sig")
        entries, warnings, errors = parse_pasted_listings(text, default_seen_at="2026-12-26")
        self.assertEqual(errors, [])
        self.assertTrue(any("personal/contact" in w for w in warnings))
        entries[0].origin = "facebook_manual"
        entries[0].data_kind = "observed"

        t0 = "2026-12-26T12:00:00+00:00"
        t1 = "2026-12-26T15:30:00+00:00"
        self.db.import_batch(entries, captured_at=t0)
        first = self.db.list_listings(source="facebook-marketplace")[0]
        self.assertEqual(first["data_kind"], "observed")
        self.assertEqual(first["captured_at"], t0)
        self.assertIsNone(first["distance_value"])
        self.assertIn("distance", first["unknowns"])

        # Re-capturing manually updates capture timestamp
        self.db.import_batch(entries, captured_at=t1)
        second = self.db.list_listings(source="facebook-marketplace")[0]
        self.assertEqual(second["captured_at"], t1)

        # Manual-only status and never auto-polled
        fb_wl = self.db.create_watchlist(
            {"name": "FB Manual Watch", "source_filter": "facebook-marketplace", "keywords": "vise"}
        )
        plan = build_refresh_plan([fb_wl], self.db.list_source_statuses())
        self.assertEqual(plan[0]["action"], "manual_only")

        class ForbiddenFBProvider:
            name = "facebook-marketplace"
            is_synthetic = False
            supports_scheduled_refresh = False

            def fetch(self, query):
                raise AssertionError("Must never poll Facebook")

        with self.assertRaises(ValueError):
            run_provider_refresh(
                self.db,
                ForbiddenFBProvider(),
                LocalPickupQuery("US", "00010", 20),
            )

    def test_legacy_db_schema_migrates_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "legacy.db"
            conn = sqlite3.connect(str(db_path))
            conn.execute(
                """
                CREATE TABLE listings (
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
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.commit()
            conn.close()

            with TrackerDB(db_path) as migrated:
                cols = {r["name"] for r in migrated.conn.execute("PRAGMA table_info(listings)").fetchall()}
                self.assertIn("data_kind", cols)
                self.assertIn("distance_value", cols)
                self.assertIn("captured_at", cols)
                self.assertEqual(migrated.list_watchlists(), [])

    def test_api_watchlists_facebook_manual_and_synthetic_refresh(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "ext_server.db"
            server = create_server(db_path=db_path, host="127.0.0.1", port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_port}"
            try:
                def req_json(method: str, path: str, body: dict | None = None):
                    data = json.dumps(body).encode("utf-8") if body is not None else None
                    req = urllib.request.Request(f"{base}{path}", data=data, method=method)
                    req.add_header("Content-Type", "application/json")
                    with urllib.request.urlopen(req) as r:
                        return r.status, json.loads(r.read().decode("utf-8"))

                st, wl_demo = req_json("POST", "/api/watchlists/demo", {})
                self.assertEqual(st, 200)
                self.assertEqual(wl_demo["created"], 2)

                st, ref1 = req_json(
                    "POST",
                    "/api/providers/ebay-synthetic/refresh",
                    {"snapshot": "initial", "simulate_failures": 0},
                )
                self.assertEqual(st, 200)
                self.assertTrue(ref1["is_synthetic"])

                st, ref2 = req_json(
                    "POST",
                    "/api/providers/ebay-synthetic/refresh",
                    {"snapshot": "update", "simulate_failures": 0},
                )
                self.assertEqual(st, 200)
                self.assertTrue(any(r["summary"]["price_changes"] >= 1 for r in ref2["results"]))

                st, fb = req_json(
                    "POST",
                    "/api/import/facebook-manual",
                    {"text": "Title: Shared Lamp\nPrice: $25 USD\nArea: North Synthetic Zone\n"},
                )
                self.assertEqual(st, 200)
                self.assertEqual(fb["integration_mode"], "manual-only")

                st, sources = req_json("GET", "/api/sources")
                self.assertEqual(st, 200)
                names = {s["source"] for s in sources["sources"]}
                self.assertIn("ebay-browse-synthetic", names)
                self.assertIn("facebook-marketplace", names)

                st, dig = req_json("GET", "/api/digest?since=2026-12-20")
                self.assertEqual(st, 200)
                self.assertIn("new_nearby", dig)
                self.assertIn("price_drops", dig)
                self.assertIn("source_freshness", dig)
                self.assertGreaterEqual(dig["totals"]["price_drops"], 2)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_cli_demo_with_watchlists_and_sources(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "cli_ext.db"
            proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "marketplace_tracker",
                    "--db",
                    str(db_path),
                    "demo",
                    "--reset",
                    "--with-watchlists",
                    "--since",
                    "2026-12-20",
                ],
                cwd=str(PROJECT_ROOT),
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("## New Nearby", proc.stdout)
            self.assertIn("## Price Drops", proc.stdout)
            self.assertIn("## Watching", proc.stdout)
            self.assertIn("## Source Freshness", proc.stdout)
            self.assertIn("facebook-marketplace", proc.stdout)
            self.assertIn("[SYNTHETIC]", proc.stdout)


if __name__ == "__main__":
    unittest.main()
