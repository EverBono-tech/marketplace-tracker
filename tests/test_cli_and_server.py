"""End-to-end tests for the CLI entry point and localhost HTTP server."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from marketplace_tracker.server import create_server

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class CLIAndServerTests(unittest.TestCase):
    def _run_cli(self, db_path: Path, *args: str, stdin_text: str | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "marketplace_tracker", "--db", str(db_path), *args],
            cwd=str(PROJECT_ROOT),
            input=stdin_text,
            text=True,
            capture_output=True,
            check=False,
        )

    def test_cli_demo_list_update_paste_and_digest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "test.db"

            demo = self._run_cli(db_path, "demo", "--reset", "--since", "2026-12-20")
            self.assertEqual(demo.returncode, 0, demo.stderr)
            self.assertIn("Marketplace Tracker Digest", demo.stdout)
            self.assertIn("Conical Burr Espresso Grinder", demo.stdout)
            self.assertIn("ignored personal/contact", demo.stdout)

            listed = self._run_cli(db_path, "list", "--favorites", "--json")
            self.assertEqual(listed.returncode, 0, listed.stderr)
            favs = json.loads(listed.stdout)
            self.assertGreaterEqual(len(favs), 2)

            target_id = favs[0]["id"]
            upd = self._run_cli(db_path, "update", str(target_id), "--status", "considering", "--notes", "CLI note")
            self.assertEqual(upd.returncode, 0, upd.stderr)

            pasted = self._run_cli(
                db_path,
                "paste",
                "--seen-at",
                "2026-12-26",
                "--json",
                stdin_text="Title: Kettlebell 16kg\nPrice: $40 CAD\nArea: Downtown\nSeller: Drop Me\n",
            )
            self.assertEqual(pasted.returncode, 0, pasted.stderr)
            paste_res = json.loads(pasted.stdout)
            self.assertEqual(paste_res["inserted"], 1)
            self.assertTrue(any("personal/contact" in w for w in paste_res["warnings"]))

            dig = self._run_cli(db_path, "digest", "--since", "2026-12-25", "--json")
            self.assertEqual(dig.returncode, 0, dig.stderr)
            dig_data = json.loads(dig.stdout)
            self.assertTrue(any(item["title"] == "Kettlebell 16kg" for item in dig_data["newly_seen"]))

    def test_server_ui_and_api_crud(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "server.db"
            server = create_server(db_path=db_path, host="127.0.0.1", port=0)
            port = server.server_port
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{port}"
            try:
                with urllib.request.urlopen(f"{base}/") as resp:
                    self.assertEqual(resp.status, 200)
                    html = resp.read().decode("utf-8")
                    self.assertIn("Marketplace Tracker", html)
                    self.assertIn("Content-Security-Policy", resp.headers)

                def request_json(method: str, path: str, body: dict | None = None, headers: dict | None = None):
                    data = json.dumps(body).encode("utf-8") if body is not None else None
                    req = urllib.request.Request(f"{base}{path}", data=data, method=method)
                    req.add_header("Content-Type", "application/json")
                    for k, v in (headers or {}).items():
                        req.add_header(k, v)
                    with urllib.request.urlopen(req) as r:
                        return r.status, json.loads(r.read().decode("utf-8"))

                status, demo_res = request_json("POST", "/api/demo", {})
                self.assertEqual(status, 200)
                self.assertGreater(demo_res["inserted"], 0)

                status, listing_data = request_json("GET", "/api/listings?q=Espresso")
                self.assertEqual(status, 200)
                self.assertEqual(listing_data["count"], 1)
                lid = listing_data["listings"][0]["id"]

                # Update favorite, notes, and price
                status, patched = request_json(
                    "PATCH",
                    f"/api/listings/{lid}",
                    {"notes": "Updated via API", "price": "139 CAD"},
                )
                self.assertEqual(status, 200)
                self.assertEqual(patched["notes"], "Updated via API")
                self.assertEqual(patched["price_cents"], 13900)
                self.assertEqual(len(patched["price_history"]), 3)

                # Reject unsafe URL
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    request_json("PATCH", f"/api/listings/{lid}", {"url": "javascript:alert(1)"})
                self.assertEqual(ctx.exception.code, 400)
                ctx.exception.close()

                # Reject cross-origin mutation
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    request_json(
                        "POST",
                        "/api/import/paste",
                        {"text": "Title: Should Reject"},
                        headers={"Origin": "https://evil.example"},
                    )
                self.assertEqual(ctx.exception.code, 403)
                ctx.exception.close()

                # Digest endpoint
                status, dig = request_json("GET", "/api/digest?since=2026-12-20")
                self.assertEqual(status, 200)
                self.assertIn("markdown", dig)
                self.assertGreaterEqual(dig["totals"]["price_changes"], 3)

                # Delete endpoint
                status, deleted = request_json("DELETE", f"/api/listings/{lid}")
                self.assertEqual(status, 200)
                self.assertTrue(deleted["deleted"])
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
