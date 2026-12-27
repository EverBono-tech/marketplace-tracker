"""Tests for SQLite persistence, deduplication, price history, and digest generation."""

from __future__ import annotations

import unittest
from pathlib import Path

from marketplace_tracker.db import TrackerDB
from marketplace_tracker.digest import generate_digest, render_digest_markdown
from marketplace_tracker.models import ListingInput
from marketplace_tracker.parser import parse_csv_listings

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


class DBAndDigestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = TrackerDB(":memory:")

    def tearDown(self) -> None:
        self.db.close()

    def test_fixture_batches_dedupe_upgrade_and_track_price_history(self) -> None:
        b1_entries, _, b1_errors = parse_csv_listings((FIXTURES / "sample_listings.csv").read_text(encoding="utf-8-sig"))
        self.assertEqual(b1_errors, [])
        s1 = self.db.import_batch(b1_entries)
        # 8 rows, 1 duplicate URL with tracking params -> 7 inserted, 1 duplicate
        self.assertEqual(s1.inserted, 7)
        self.assertEqual(s1.duplicates, 1)

        b2_entries, _, b2_errors = parse_csv_listings(
            (FIXTURES / "sample_listings_update.csv").read_text(encoding="utf-8-sig")
        )
        self.assertEqual(b2_errors, [])
        s2 = self.db.import_batch(b2_entries)
        # Only Standing Desk Frame is brand new; others match existing rows.
        self.assertEqual(s2.inserted, 1)
        self.assertEqual(s2.price_changes, 3)

        grinder = self.db.list_listings(query="Espresso Grinder")[0]
        self.assertEqual(grinder["price_cents"], 14500)
        self.assertEqual(grinder["previous_price_cents"], 18000)
        self.assertEqual(grinder["price_delta_cents"], -3500)
        self.assertEqual(len(grinder["price_history"]), 2)
        # User-curated favorite/status from batch 1 must survive re-import!
        self.assertTrue(grinder["favorite"])
        self.assertEqual(grinder["status"], "watching")
        self.assertIn("dosing cup", grinder["notes"])

        # Bookshelf upgraded with URL in batch 2
        shelf = self.db.list_listings(query="Bookshelf")[0]
        self.assertEqual(shelf["canonical_url"], "https://community-swap.example.test/items/bookshelf-309")

        # Camping chair matched uniquely even though batch 1 lacked coarse area
        chair = self.db.list_listings(query="Camping Chair")[0]
        self.assertEqual(chair["coarse_area"], "Central")
        self.assertEqual(chair["price_cents"], 1800)

        # Re-importing batch 2 again should be idempotent (no duplicate price observations!)
        s3 = self.db.import_batch(b2_entries)
        self.assertEqual(s3.inserted, 0)
        self.assertEqual(s3.price_changes, 0)
        grinder_after = self.db.list_listings(query="Espresso Grinder")[0]
        self.assertEqual(len(grinder_after["price_history"]), 2)

    def test_distinct_urls_same_title_do_not_merge(self) -> None:
        self.db.upsert_listing(
            ListingInput(
                title="IKEA Desk",
                source="local-board",
                url="https://local.example.test/desk-1",
                canonical_url="https://local.example.test/desk-1",
                coarse_area="Midtown",
                seen_at="2026-12-20",
            )
        )
        self.db.upsert_listing(
            ListingInput(
                title="IKEA Desk",
                source="local-board",
                url="https://local.example.test/desk-2",
                canonical_url="https://local.example.test/desk-2",
                coarse_area="Midtown",
                seen_at="2026-12-21",
            )
        )
        self.assertEqual(len(self.db.list_listings(query="IKEA Desk")), 2)

    def test_ambiguous_areales_match_is_not_merged(self) -> None:
        self.db.upsert_listing(
            ListingInput(
                title="Folding Chair",
                source="local-board",
                coarse_area="East",
                seen_at="2026-12-20",
            )
        )
        self.db.upsert_listing(
            ListingInput(
                title="Folding Chair",
                source="local-board",
                coarse_area="West",
                seen_at="2026-12-20",
            )
        )
        _, outcome, _, warn = self.db.upsert_listing(
            ListingInput(
                title="Folding Chair",
                source="local-board",
                coarse_area=None,
                seen_at="2026-12-21",
            )
        )
        self.assertEqual(outcome, "inserted")
        self.assertIsNotNone(warn)
        self.assertEqual(len(self.db.list_listings(query="Folding Chair")), 3)

    def test_currency_change_is_recorded_and_flagged(self) -> None:
        lid, _, _, _ = self.db.upsert_listing(
            ListingInput(
                title="Camera Lens",
                source="local-board",
                url="https://local.example.test/lens-1",
                canonical_url="https://local.example.test/lens-1",
                price_cents=10000,
                currency="USD",
                seen_at="2026-12-20",
            )
        )
        self.db.upsert_listing(
            ListingInput(
                title="Camera Lens",
                source="local-board",
                url="https://local.example.test/lens-1",
                canonical_url="https://local.example.test/lens-1",
                price_cents=10000,
                currency="CAD",
                seen_at="2026-12-24",
            )
        )
        item = self.db.get_listing(lid)
        assert item is not None
        self.assertEqual(len(item["price_history"]), 2)
        self.assertIsNone(item["price_delta_cents"])

        digest = generate_digest(self.db, since="2026-12-20")
        self.assertEqual(len(digest["price_changes"]), 1)
        self.assertEqual(digest["price_changes"][0]["delta_display"], "currency changed")

    def test_search_filter_sort_and_digest_markdown(self) -> None:
        b1, _, _ = parse_csv_listings((FIXTURES / "sample_listings.csv").read_text(encoding="utf-8-sig"))
        b2, _, _ = parse_csv_listings((FIXTURES / "sample_listings_update.csv").read_text(encoding="utf-8-sig"))
        self.db.import_batch(b1)
        self.db.import_batch(b2)

        favs = self.db.list_listings(favorites_only=True)
        self.assertEqual(len(favs), 2)

        by_area = self.db.list_listings(area="riverdale")
        self.assertEqual(len(by_area), 1)
        self.assertEqual(by_area[0]["title"], "Conical Burr Espresso Grinder")

        unknown_source = self.db.list_listings(source="__unknown__")
        self.assertEqual(unknown_source, [])

        digest = generate_digest(self.db, since="2026-12-24")
        self.assertEqual(digest["totals"]["newly_seen"], 1)  # Standing Desk Frame
        self.assertEqual(digest["totals"]["price_changes"], 3)  # Grinder, Bike, Lamp
        self.assertEqual(digest["totals"]["followed"], 2)  # Grinder, Bike
        self.assertGreaterEqual(digest["totals"]["with_unknowns"], 1)

        md = render_digest_markdown(digest)
        self.assertIn("## New Nearby", md)
        self.assertIn("## Price Drops", md)
        self.assertIn("## Watching", md)
        self.assertIn("## Source Freshness", md)
        self.assertIn("## Clear Unknowns", md)
        self.assertIn("distance unknown", md)
        self.assertIn("currency", md)
        self.assertIn("https://local-board.example.test/listings/1001", md)


if __name__ == "__main__":
    unittest.main()
