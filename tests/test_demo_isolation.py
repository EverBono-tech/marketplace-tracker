"""Regression tests for demo database isolation and safe repeat resets."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from marketplace_tracker.db import (
    DEMO_DB_MARKER_KEY,
    DEMO_DB_MARKER_VALUE,
    TrackerDB,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _run_cli(
    cwd: Path,
    *args: str,
    stdin_text: str | None = None,
    project_root: Path = PROJECT_ROOT,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{project_root}{os.pathsep}{existing}" if existing else str(project_root)
    return subprocess.run(
        [sys.executable, "-m", "marketplace_tracker", *args],
        cwd=str(cwd),
        env=env,
        input=stdin_text,
        text=True,
        capture_output=True,
        check=False,
    )


class DemoIsolationTests(unittest.TestCase):
    def test_demo_and_normal_commands_use_separate_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)

            # Normal command defaults to data/marketplace.db.
            add_res = _run_cli(
                work,
                "paste",
                "--seen-at",
                "2026-12-26",
                stdin_text="Title: Saved Personal Desk\nPrice: $120 CAD\nArea: Midtown\n",
            )
            self.assertEqual(add_res.returncode, 0, add_res.stderr)
            user_db = work / "data" / "marketplace.db"
            demo_db = work / "data" / "marketplace-demo.db"
            self.assertTrue(user_db.exists())
            self.assertFalse(demo_db.exists())

            user_before = _sha256(user_db)

            # Demo defaults to data/marketplace-demo.db and leaves user DB untouched.
            demo_res = _run_cli(work, "demo", "--reset", "--since", "2026-12-20")
            self.assertEqual(demo_res.returncode, 0, demo_res.stderr)
            self.assertTrue(demo_db.exists())
            self.assertIn("data\\marketplace-demo.db" if os.name == "nt" else "data/marketplace-demo.db", demo_res.stdout)
            self.assertEqual(_sha256(user_db), user_before)

            listed = _run_cli(work, "list", "--json")
            self.assertEqual(listed.returncode, 0, listed.stderr)
            items = json.loads(listed.stdout)
            self.assertEqual([item["title"] for item in items], ["Saved Personal Desk"])

    def test_demo_refuses_nonexistent_default_user_db_without_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            for db_arg in (
                "data/marketplace.db",
                "./data/../data/marketplace.db",
                str((work / "data" / "marketplace.db").resolve()),
            ):
                res = _run_cli(work, "--db", db_arg, "demo", "--reset")
                self.assertNotEqual(res.returncode, 0)
                self.assertIn("choose a new", res.stderr.lower())
                self.assertFalse((work / "data").exists())

    def test_demo_preserves_existing_ordinary_db_byte_for_byte(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            saved_db = work / "saved-listings.db"
            with TrackerDB(saved_db) as db:
                db.conn.execute("PRAGMA journal_mode = DELETE;")
                db.conn.commit()
            add_res = _run_cli(
                work,
                "--db",
                str(saved_db),
                "paste",
                "--seen-at",
                "2026-12-26",
                stdin_text="Title: Keep This Listing\nPrice: $90 CAD\nArea: Eastside\n",
            )
            self.assertEqual(add_res.returncode, 0, add_res.stderr)

            # Also test alias pointing at the same ordinary DB.
            alias_db = work / "sub" / ".." / "saved-listings.db"
            before_bytes = saved_db.read_bytes()
            before_sidecars = sorted(p.name for p in work.glob("saved-listings.db-*"))

            for target in (str(saved_db), str(alias_db)):
                for extra_args in ((), ("--reset",)):
                    res = _run_cli(work, "--db", target, "demo", *extra_args)
                    self.assertNotEqual(res.returncode, 0)
                    self.assertIn("non-demo", res.stderr.lower())
                    self.assertEqual(saved_db.read_bytes(), before_bytes)
                    self.assertEqual(sorted(p.name for p in work.glob("saved-listings.db-*")), before_sidecars)

    def test_demo_preserves_hardlink_alias_to_default_user_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            user_db = work / "data" / "marketplace.db"
            _run_cli(work, "paste", stdin_text="Title: Hardlink Saved Item\nPrice: $40 CAD\n")
            alias = work / "alias-copy.db"
            os.link(user_db, alias)
            before_bytes = user_db.read_bytes()

            res = _run_cli(work, "--db", str(alias), "demo", "--reset")
            self.assertNotEqual(res.returncode, 0)
            self.assertEqual(user_db.read_bytes(), before_bytes)

    def test_demo_preserves_unknown_file_legacy_and_non_demo_marker_dbs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)

            # 1. Unknown non-SQLite file
            unknown = work / "notes.db"
            unknown.write_bytes(b"personal notes - not sqlite")
            unknown_before = unknown.read_bytes()
            for extra in ((), ("--reset",)):
                res = _run_cli(work, "--db", str(unknown), "demo", *extra)
                self.assertNotEqual(res.returncode, 0)
                self.assertEqual(unknown.read_bytes(), unknown_before)

            # 2. Legacy SQLite DB (no tracker_meta table)
            legacy = work / "legacy.db"
            conn = sqlite3.connect(str(legacy))
            conn.execute("CREATE TABLE listings (id INTEGER PRIMARY KEY, title TEXT NOT NULL)")
            conn.execute("INSERT INTO listings (title) VALUES ('Legacy Saved Item')")
            conn.commit()
            conn.close()
            legacy_before = legacy.read_bytes()
            for extra in ((), ("--reset",)):
                res = _run_cli(work, "--db", str(legacy), "demo", *extra)
                self.assertNotEqual(res.returncode, 0)
                self.assertEqual(legacy.read_bytes(), legacy_before)

            # 3. SQLite DB with non-demo tracker_meta marker
            marked_user = work / "marked-user.db"
            with TrackerDB(marked_user) as db:
                db.conn.execute(
                    "INSERT INTO tracker_meta (key, value) VALUES (?, ?)",
                    (DEMO_DB_MARKER_KEY, "user"),
                )
                db.conn.commit()
            marked_before = marked_user.read_bytes()
            for extra in ((), ("--reset",)):
                res = _run_cli(work, "--db", str(marked_user), "demo", *extra)
                self.assertNotEqual(res.returncode, 0)
                self.assertIn("non-demo", res.stderr.lower())
                self.assertEqual(marked_user.read_bytes(), marked_before)

            # 4. Sidecar path and directory path refused
            res_wal = _run_cli(work, "--db", str(work / "foo.db-wal"), "demo", "--reset")
            self.assertNotEqual(res_wal.returncode, 0)
            res_dir = _run_cli(work, "--db", str(work), "demo", "--reset")
            self.assertNotEqual(res_dir.returncode, 0)

    def test_demo_preserves_unmarked_wal_db_and_sidecar(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            wal_db = work / "wal-saved.db"
            conn = sqlite3.connect(str(wal_db))
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("CREATE TABLE listings (id INTEGER PRIMARY KEY, title TEXT NOT NULL)")
            conn.execute("INSERT INTO listings (title) VALUES ('WAL Saved Item')")
            conn.commit()
            wal_path = Path(f"{wal_db}-wal")
            self.assertTrue(wal_path.exists())
            db_before = wal_db.read_bytes()
            wal_before = wal_path.read_bytes()
            try:
                res = _run_cli(work, "--db", str(wal_db), "demo", "--reset")
                self.assertNotEqual(res.returncode, 0)
                self.assertEqual(wal_db.read_bytes(), db_before)
                self.assertEqual(wal_path.read_bytes(), wal_before)
            finally:
                conn.close()

    def test_demo_repeat_and_reset_on_marked_demo_db_without_unlinking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            demo_db = work / "data" / "marketplace-demo.db"

            first = _run_cli(work, "demo", "--with-watchlists", "--since", "2026-12-20")
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertTrue(demo_db.exists())
            stat_before = demo_db.stat()

            with TrackerDB(demo_db) as db:
                self.assertTrue(db.is_demo_db())
                initial_count = len(db.list_listings())
                self.assertEqual(initial_count, 17)
                # Add a temporary row to verify --reset actually rebuilds data.
                db.conn.execute(
                    """
                    INSERT INTO listings (
                        dedupe_key, fallback_key, title, first_seen_at, last_seen_at,
                        status, favorite, notes, data_kind, created_at, updated_at
                    )
                    VALUES ('tmp-k', 'tmp-f', 'Temp Demo Extra', '2026-12-26', '2026-12-26',
                            'new', 0, '', 'observed', '2026-12-26T00:00:00+00:00', '2026-12-26T00:00:00+00:00')
                    """
                )
                db.conn.commit()
                self.assertEqual(len(db.list_listings()), 18)

            # Repeat without --reset stays idempotent and keeps existing rows.
            repeat = _run_cli(work, "demo", "--with-watchlists", "--since", "2026-12-20")
            self.assertEqual(repeat.returncode, 0, repeat.stderr)
            with TrackerDB(demo_db) as db:
                self.assertEqual(len(db.list_listings()), 18)

            # Repeat with --reset transactionally rebuilds WITHOUT unlinking the file.
            reset = _run_cli(work, "demo", "--reset", "--with-watchlists", "--since", "2026-12-20")
            self.assertEqual(reset.returncode, 0, reset.stderr)
            stat_after = demo_db.stat()
            self.assertEqual(stat_before.st_dev, stat_after.st_dev)
            self.assertEqual(stat_before.st_ino, stat_after.st_ino)
            with TrackerDB(demo_db) as db:
                self.assertTrue(db.is_demo_db())
                row = db.conn.execute(
                    "SELECT value FROM tracker_meta WHERE key = ?",
                    (DEMO_DB_MARKER_KEY,),
                ).fetchone()
                self.assertEqual(row["value"], DEMO_DB_MARKER_VALUE)
                titles = {item["title"] for item in db.list_listings()}
                self.assertNotIn("Temp Demo Extra", titles)
                self.assertEqual(len(titles), 17)

    def test_failed_reset_preserves_demo_edits_and_normal_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            checkout = work / "checkout"
            shutil.copytree(PROJECT_ROOT / "marketplace_tracker", checkout / "marketplace_tracker")
            shutil.copytree(PROJECT_ROOT / "fixtures", checkout / "fixtures")
            demo_args = ("--db", "data/marketplace-demo.db")
            for args, text in (
                (("paste",), "Title: Fictional Saved Desk\nPrice: 120 CAD\n"),
                (("demo", "--with-watchlists"), None),
                ((*demo_args, "update", "1", "--favorite", "--notes", "Keep this fictional note"), None),
            ):
                result = _run_cli(work, *args, stdin_text=text, project_root=checkout)
                self.assertEqual(result.returncode, 0, result.stderr)

            before = _run_cli(work, *demo_args, "list", "--json", project_root=checkout)
            self.assertEqual(before.returncode, 0, before.stderr)
            self.assertIn("Keep this fictional note", before.stdout)
            normal_db = work / "data" / "marketplace.db"
            normal_hash = _sha256(normal_db)
            demo_db = work / "data" / "marketplace-demo.db"
            demo_hash = _sha256(demo_db)

            # Fail the second fixture read after the first batch has been imported.
            (checkout / "fixtures" / "sample_listings_update.csv").unlink()
            failed = _run_cli(work, "demo", "--reset", "--with-watchlists", project_root=checkout)
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn("sample_listings_update.csv", failed.stderr)
            self.assertEqual(_sha256(normal_db), normal_hash)
            self.assertEqual(_sha256(demo_db), demo_hash)
            after = _run_cli(work, *demo_args, "list", "--json", project_root=checkout)
            self.assertEqual(after.returncode, 0, after.stderr)
            self.assertEqual(json.loads(after.stdout), json.loads(before.stdout))

    def test_demo_reset_refuses_orphan_sidecar_only_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            orphan_target = work / "orphan.db"
            orphan_wal = Path(f"{orphan_target}-wal")
            orphan_wal.write_bytes(b"stray-wal")
            res = _run_cli(work, "--db", str(orphan_target), "demo", "--reset")
            self.assertNotEqual(res.returncode, 0)
            self.assertFalse(orphan_target.exists())
            self.assertEqual(orphan_wal.read_bytes(), b"stray-wal")


if __name__ == "__main__":
    unittest.main()
