"""Tests for listing parsing, normalization, canonicalization, and privacy guards."""

from __future__ import annotations

import unittest

from marketplace_tracker.parser import (
    canonicalize_url,
    compute_dedupe_keys,
    parse_csv_listings,
    parse_pasted_listings,
    parse_price,
)


class ParserTests(unittest.TestCase):
    def test_canonicalize_url_strips_tracking_and_normalizes(self) -> None:
        raw = "HTTPS://Example.TEST:443/Items/42/?b=2&utm_source=abc&fbclid=xyz&a=1#details"
        clean, canonical, warn = canonicalize_url(raw)
        self.assertIsNone(warn)
        self.assertEqual(clean, raw)
        self.assertEqual(canonical, "https://example.test/Items/42?a=1&b=2")

    def test_canonicalize_url_rejects_unsafe_scheme(self) -> None:
        clean, canonical, warn = canonicalize_url("javascript:alert(1)")
        self.assertIsNone(clean)
        self.assertIsNone(canonical)
        self.assertIsNotNone(warn)

    def test_parse_price_preserves_unknown_currency(self) -> None:
        cents, curr, warn = parse_price("$80")
        self.assertEqual(cents, 8000)
        self.assertIsNone(curr)
        self.assertIsNone(warn)

    def test_parse_price_detects_codes_symbols_and_free(self) -> None:
        self.assertEqual(parse_price("CA$45.50"), (4550, "CAD", None))
        self.assertEqual(parse_price("$1,250 USD"), (125000, "USD", None))
        self.assertEqual(parse_price("€90"), (9000, "EUR", None))
        self.assertEqual(parse_price("Free", "CAD"), (0, "CAD", None))

    def test_parse_price_handles_invalid_and_negative(self) -> None:
        cents, _, warn = parse_price("make an offer")
        self.assertIsNone(cents)
        self.assertIsNotNone(warn)
        cents_neg, _, warn_neg = parse_price("-10 USD")
        self.assertIsNone(cents_neg)
        self.assertIsNotNone(warn_neg)
        cents_neg2, _, warn_neg2 = parse_price("-$10")
        self.assertIsNone(cents_neg2)
        self.assertIsNotNone(warn_neg2)

    def test_csv_ignores_pii_columns_and_handles_bom(self) -> None:
        csv_text = (
            "\ufefftitle,source,seller_name,email,phone,price,currency,coarse_area,url\n"
            "Test Lamp,local-board,Fake Person,fake@example.test,555-0100,40,CAD,Midtown,https://local.example.test/1\n"
            ",local-board,,, ,10,CAD,Midtown,\n"
        )
        entries, warnings, errors = parse_csv_listings(csv_text, default_seen_at="2026-12-26")
        self.assertEqual(len(entries), 1)
        self.assertEqual(len(errors), 1)
        self.assertTrue(any("personal/contact" in w for w in warnings))
        self.assertEqual(entries[0].title, "Test Lamp")
        self.assertEqual(entries[0].price_cents, 4000)
        self.assertEqual(entries[0].currency, "CAD")
        self.assertNotIn("Fake Person", entries[0].notes)
        self.assertNotIn("555-0100", entries[0].notes)

    def test_paste_parses_structured_freeform_and_strips_pii(self) -> None:
        text = (
            "Title: Camp Stove\n"
            "Source: local-board\n"
            "Price: $55 CAD\n"
            "Link: https://local.example.test/stove?utm_campaign=x\n"
            "Area: Westside\n"
            "Seller: Ignore Me\n"
            "Phone: 555-0199\n"
            "---\n"
            "Vintage Desk Chair\n"
            "CA$70\n"
            "https://thrift.example.test/chair/9\n"
            "Small scratch on armrest.\n"
        )
        entries, warnings, errors = parse_pasted_listings(text, default_seen_at="2026-12-26")
        self.assertEqual(errors, [])
        self.assertEqual(len(entries), 2)
        self.assertTrue(any("personal/contact" in w for w in warnings))
        self.assertEqual(entries[0].canonical_url, "https://local.example.test/stove")
        self.assertEqual(entries[0].price_cents, 5500)
        self.assertEqual(entries[0].currency, "CAD")
        self.assertEqual(entries[0].coarse_area, "Westside")
        self.assertEqual(entries[1].title, "Vintage Desk Chair")
        self.assertEqual(entries[1].price_cents, 7000)
        self.assertEqual(entries[1].currency, "CAD")
        self.assertIn("Small scratch", entries[1].notes)

    def test_dedupe_keys_distinguish_different_urls_same_title(self) -> None:
        k1, f1 = compute_dedupe_keys("https://a.example.test/1", "board", "Oak Desk", "North")
        k2, f2 = compute_dedupe_keys("https://a.example.test/2", "board", "Oak Desk", "North")
        self.assertNotEqual(k1, k2)
        self.assertEqual(f1, f2)


if __name__ == "__main__":
    unittest.main()
