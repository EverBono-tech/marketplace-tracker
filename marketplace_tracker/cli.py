"""Command-line entry point for Marketplace Tracker."""

from __future__ import annotations

import argparse
import json
import sys
from contextlib import nullcontext
from pathlib import Path
from typing import Optional

from .db import DEFAULT_DB_PATH, DEFAULT_DEMO_DB_PATH, TrackerDB, check_demo_db_target
from .digest import generate_digest, render_digest_markdown
from .models import VALID_RADIUS_UNITS, VALID_STATUSES
from .parser import parse_csv_listings, parse_pasted_listings
from .providers import (
    LocalPickupQuery,
    SyntheticEbayBrowseProvider,
    build_refresh_plan,
    compute_source_freshness,
    run_provider_refresh,
)
from .server import run_server

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FIXTURES_DIR = PROJECT_ROOT / "fixtures"


def _print_summary(label: str, summary: dict[str, object], parse_warnings: list[str], parse_errors: list[str]) -> None:
    print(
        f"{label}: inserted={summary['inserted']} updated={summary['updated']} "
        f"duplicates={summary['duplicates']} price_changes={summary['price_changes']} "
        f"skipped={len(parse_errors)}"
    )
    for w in parse_warnings + list(summary["warnings"]):  # type: ignore[arg-type]
        print(f"  warning: {w}")
    for e in parse_errors + list(summary["errors"]):  # type: ignore[arg-type]
        print(f"  error: {e}")


def load_synthetic_watchlists(db: TrackerDB) -> list[dict[str, object]]:
    path = FIXTURES_DIR / "synthetic_watchlists.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    created: list[dict[str, object]] = []
    existing_names = {wl["name"] for wl in db.list_watchlists()}
    for item in payload.get("watchlists", []):
        if item["name"] in existing_names:
            continue
        created.append(db.create_watchlist(item))
    return created


def cmd_import_csv(args: argparse.Namespace) -> int:
    csv_path = Path(args.file)
    if not csv_path.exists():
        print(f"File not found: {csv_path}", file=sys.stderr)
        return 1
    content = csv_path.read_text(encoding="utf-8-sig")
    entries, warnings, errors = parse_csv_listings(content, default_seen_at=args.seen_at)
    with TrackerDB(args.db) as db:
        summary = db.import_batch(entries)
    summary.skipped = len(errors)
    if args.json:
        out = summary.to_dict()
        out["warnings"] = warnings + out["warnings"]  # type: ignore[operator]
        out["errors"] = errors + out["errors"]  # type: ignore[operator]
        print(json.dumps(out, indent=2))
    else:
        _print_summary(f"Imported {csv_path.name}", summary.to_dict(), warnings, errors)
    return 0 if (entries or not errors) else 1


def cmd_paste(args: argparse.Namespace) -> int:
    if args.file:
        text = Path(args.file).read_text(encoding="utf-8-sig")
    elif args.text:
        text = args.text
    else:
        text = sys.stdin.read()
    entries, warnings, errors = parse_pasted_listings(text, default_seen_at=args.seen_at)
    if args.facebook:
        for entry in entries:
            entry.source = "facebook-marketplace"
            entry.origin = "facebook_manual"
            entry.data_kind = "observed"
    with TrackerDB(args.db) as db:
        summary = db.import_batch(entries)
    summary.skipped = len(errors)
    if args.json:
        out = summary.to_dict()
        out["warnings"] = warnings + out["warnings"]  # type: ignore[operator]
        out["errors"] = errors + out["errors"]  # type: ignore[operator]
        print(json.dumps(out, indent=2))
    else:
        label = "Facebook manual capture (observed)" if args.facebook else "Imported pasted text"
        _print_summary(label, summary.to_dict(), warnings, errors)
    return 0 if (entries or not errors) else 1


def cmd_demo(args: argparse.Namespace) -> int:
    batch1 = FIXTURES_DIR / "sample_listings.csv"
    batch2 = FIXTURES_DIR / "sample_listings_update.csv"
    paste_file = FIXTURES_DIR / "sample_paste.txt"
    fb_file = FIXTURES_DIR / "sample_facebook_manual.txt"

    db_path = Path(args.db)
    allowed, is_existing_demo, reason = check_demo_db_target(db_path)
    if not allowed:
        print(f"Error: {reason}. Please choose a new demo database path.", file=sys.stderr)
        return 1

    rebuilding = is_existing_demo and args.reset
    with TrackerDB(db_path) as db, (db.rebuild_demo() if rebuilding else nullcontext()):
        if not is_existing_demo:
            db.mark_as_demo_db()

        for label, path in (("Batch 1 CSV", batch1), ("Batch 2 CSV", batch2)):
            e, w, err = parse_csv_listings(path.read_text(encoding="utf-8-sig"))
            s = db.import_batch(e)
            s.skipped = len(err)
            _print_summary(label, s.to_dict(), w, err)
            if rebuilding and (err or s.errors):
                raise ValueError("Demo fixture import failed during reset.")
        e, w, err = parse_pasted_listings(paste_file.read_text(encoding="utf-8-sig"))
        s = db.import_batch(e)
        s.skipped = len(err)
        _print_summary("Sample paste", s.to_dict(), w, err)
        if rebuilding and (err or s.errors):
            raise ValueError("Demo fixture import failed during reset.")

        if args.with_watchlists:
            created_wls = load_synthetic_watchlists(db)
            print(f"Synthetic watchlists: created={len(created_wls)}")
            if rebuilding or fb_file.exists():
                fe, fw, ferr = parse_pasted_listings(fb_file.read_text(encoding="utf-8-sig"))
                for item in fe:
                    item.source = "facebook-marketplace"
                    item.origin = "facebook_manual"
                    item.data_kind = "observed"
                fs = db.import_batch(fe)
                fs.skipped = len(ferr)
                _print_summary("Facebook manual sample (observed)", fs.to_dict(), fw, ferr)
                if rebuilding and (ferr or fs.errors):
                    raise ValueError("Demo fixture import failed during reset.")

            for wl in db.list_watchlists(enabled_only=True):
                if not wl.get("postal_code") or not wl.get("radius") or not wl.get("country"):
                    continue
                q = LocalPickupQuery(
                    country=wl["country"],
                    postal_code=wl["postal_code"],
                    radius=float(wl["radius"]),
                    radius_unit=wl["radius_unit"],
                    keywords=wl.get("keywords") or "",
                )
                for snap in ("initial", "update"):
                    res = run_provider_refresh(
                        db,
                        SyntheticEbayBrowseProvider(snapshot=snap),
                        q,
                        watchlist_id=wl["id"],
                    )
                    if rebuilding and (not res["ok"] or res["summary"]["errors"]):
                        raise ValueError(f"Synthetic eBay fixture import failed: {res.get('error') or res['summary']['errors']}")
                    print(
                        f"SYNTHETIC eBay ({wl['name']} / {snap}): ok={res['ok']} "
                        f"inserted={res['summary']['inserted']} updated={res['summary']['updated']} "
                        f"price_changes={res['summary']['price_changes']}"
                    )

        print()
        digest = generate_digest(db, since=args.since or "2026-12-20")
        print(render_digest_markdown(digest), end="")

    print(f"\nDemo database ready at: {db_path}")
    print(f"Start the local UI with: python -m marketplace_tracker --db \"{db_path}\" serve")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    with TrackerDB(args.db) as db:
        items = db.list_listings(
            query=args.query,
            status=args.status,
            source=args.source,
            area=args.area,
            favorites_only=args.favorites,
            include_archived=not args.hide_archived,
            sort=args.sort,
        )
    if args.json:
        print(json.dumps(items, indent=2))
        return 0
    if not items:
        print("No matching listings.")
        return 0
    for item in items:
        fav = "*" if item["favorite"] else " "
        area = item["coarse_area"] or "unknown area"
        src = item["source"] or "unknown source"
        kind = " [SYNTHETIC]" if item.get("data_kind") == "synthetic" else ""
        hist = f" ({len(item['price_history'])} obs)" if len(item["price_history"]) > 1 else ""
        unknowns = f" [missing: {', '.join(item['unknowns'])}]" if item["unknowns"] else ""
        print(
            f"[{item['id']:>3}] {fav} {item['title']}{kind} | {item['price_display']}{hist} | "
            f"{item['distance_display']} | {item['status']} | {area} | {src}{unknowns}"
        )
        if item["canonical_url"]:
            print(f"      {item['canonical_url']}")
    return 0


def cmd_update(args: argparse.Namespace) -> int:
    patch: dict[str, object] = {}
    if args.status is not None:
        patch["status"] = args.status
    if args.favorite is not None:
        patch["favorite"] = args.favorite
    if args.notes is not None:
        patch["notes"] = args.notes
    if args.price is not None:
        patch["price"] = args.price
    if args.currency is not None:
        patch["currency"] = args.currency
    if args.area is not None:
        patch["coarse_area"] = args.area
    if not patch:
        print("Nothing to update. Pass at least one field flag.", file=sys.stderr)
        return 1
    with TrackerDB(args.db) as db:
        try:
            updated = db.update_listing(args.id, patch)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
    if updated is None:
        print(f"Listing #{args.id} not found.", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(updated, indent=2))
    else:
        print(
            f"Updated #{updated['id']}: {updated['title']} | {updated['price_display']} | "
            f"status={updated['status']} | favorite={updated['favorite']}"
        )
    return 0


def cmd_digest(args: argparse.Namespace) -> int:
    with TrackerDB(args.db) as db:
        digest = generate_digest(db, since=args.since, include_archived=args.include_archived)
    if args.json:
        print(json.dumps(digest, indent=2))
    else:
        print(render_digest_markdown(digest), end="")
    return 0


def cmd_watchlists(args: argparse.Namespace) -> int:
    with TrackerDB(args.db) as db:
        action = args.wl_action
        if action == "load-demo":
            created = load_synthetic_watchlists(db)
            print(f"Loaded {len(created)} synthetic watchlist(s) (non-real placeholder ZIPs 00010, 00020).")
            return 0
        if action == "list":
            wls = db.list_watchlists()
            if args.json:
                print(json.dumps(wls, indent=2))
            elif not wls:
                print("No watchlists saved yet.")
            else:
                for wl in wls:
                    state = "enabled" if wl["enabled"] else "paused"
                    cap = wl["max_price_display"] or "no cap"
                    zip_txt = f"{wl['country'] or '??'} {wl['postal_code'] or 'no ZIP'}"
                    rad_txt = f"{wl['radius']:g} {wl['radius_unit']}" if wl["radius"] else "no radius"
                    print(
                        f"[{wl['id']:>2}] {wl['name']} ({wl['region_label'] or 'unnamed region'}) | "
                        f"{zip_txt} / {rad_txt} | kw: {wl['keywords'] or 'any'} | cap: {cap} | {state}"
                    )
            return 0
        if action == "add":
            try:
                wl = db.create_watchlist(
                    {
                        "name": args.name,
                        "region_label": args.region,
                        "country": args.country,
                        "postal_code": args.postal_code,
                        "radius": args.radius,
                        "radius_unit": args.radius_unit,
                        "keywords": args.keywords,
                        "max_price": args.max_price,
                        "currency": args.currency,
                        "source_filter": args.source,
                        "refresh_interval_minutes": args.interval,
                    }
                )
            except ValueError as exc:
                print(f"Error: {exc}", file=sys.stderr)
                return 1
            print(json.dumps(wl, indent=2) if args.json else f"Created watchlist #{wl['id']}: {wl['name']}")
            return 0
        if action == "delete":
            deleted = db.delete_watchlist(args.id)
            if not deleted:
                print(f"Watchlist #{args.id} not found.", file=sys.stderr)
                return 1
            print(f"Deleted watchlist #{args.id}.")
            return 0
    return 1


def cmd_sources(args: argparse.Namespace) -> int:
    with TrackerDB(args.db) as db:
        sources = [compute_source_freshness(row) for row in db.list_source_statuses()]
        plan = build_refresh_plan(db.list_watchlists(), db.list_source_statuses())
    if args.json:
        print(json.dumps({"sources": sources, "refresh_plan": plan}, indent=2))
        return 0
    if not sources:
        print("No sources recorded yet.")
    else:
        for s in sources:
            print(
                f"{s['source']} [{s['integration_mode']}] freshness={s['freshness']} "
                f"last_success={s['last_success_at'] or 'never'} failures={s['consecutive_failures']}"
            )
            if s.get("last_error"):
                print(f"  last_error: {s['last_error']} (next retry: {s['next_retry_at']})")
    if plan:
        print("\nScheduled Refresh Plan (design-only):")
        for job in plan:
            print(f"  - {job['watchlist_name']} -> {job['source']}: {job['action']} ({job['reason']})")
    return 0


def cmd_refresh(args: argparse.Namespace) -> int:
    with TrackerDB(args.db) as db:
        if args.plan:
            plan = build_refresh_plan(db.list_watchlists(), db.list_source_statuses())
            print(json.dumps(plan, indent=2))
            return 0
        wls = db.list_watchlists(enabled_only=True)
        if args.watchlist is not None:
            wls = [w for w in wls if w["id"] == args.watchlist]
            if not wls:
                print(f"Enabled watchlist #{args.watchlist} not found.", file=sys.stderr)
                return 1
        if not wls:
            print("No enabled watchlists. Run `watchlists load-demo` or `watchlists add` first.", file=sys.stderr)
            return 1
        results = []
        for wl in wls:
            if not wl.get("country") or not wl.get("postal_code") or not wl.get("radius"):
                results.append({"watchlist": wl["name"], "skipped": "Missing country, postal_code, or radius."})
                continue
            q = LocalPickupQuery(
                country=wl["country"],
                postal_code=wl["postal_code"],
                radius=float(wl["radius"]),
                radius_unit=wl["radius_unit"],
                keywords=wl.get("keywords") or "",
            )
            provider = SyntheticEbayBrowseProvider(
                snapshot=args.snapshot,
                simulate_failures=args.simulate_failures,
            )
            res = run_provider_refresh(db, provider, q, watchlist_id=wl["id"])
            results.append({"watchlist": wl["name"], **res})
        print(json.dumps(results, indent=2))
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    run_server(db_path=Path(args.db), host=args.host, port=args.port)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="marketplace_tracker",
        description="Local-first, source-neutral secondhand listing tracker.",
    )
    parser.add_argument(
        "--db",
        default=None,
        help="Path to local SQLite database (default: data/marketplace.db; demo defaults to data/marketplace-demo.db).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_demo = sub.add_parser("demo", help="Load fictional fixtures and print a digest.")
    p_demo.add_argument("--reset", action="store_true", help="Transactionally rebuild a marked demo DB before loading fixtures (refuses ordinary/unmarked DBs).")
    p_demo.add_argument("--with-watchlists", action="store_true", help="Also load synthetic watchlists, Facebook manual sample, and synthetic eBay snapshots.")
    p_demo.add_argument("--since", help="Digest start date YYYY-MM-DD (default: 2026-12-20).")
    p_demo.set_defaults(func=cmd_demo)

    p_csv = sub.add_parser("import-csv", help="Import listings from a CSV file.")
    p_csv.add_argument("file", help="Path to CSV file.")
    p_csv.add_argument("--seen-at", help="Fallback seen date YYYY-MM-DD.")
    p_csv.add_argument("--json", action="store_true", help="Output JSON summary.")
    p_csv.set_defaults(func=cmd_import_csv)

    p_paste = sub.add_parser("paste", help="Import pasted listing text from file, --text, or stdin.")
    p_paste.add_argument("--file", help="Path to text file containing pasted listing block(s).")
    p_paste.add_argument("--text", help="Inline pasted text.")
    p_paste.add_argument("--seen-at", help="Fallback seen date YYYY-MM-DD.")
    p_paste.add_argument("--facebook", action="store_true", help="Mark as manual Facebook capture (observed, no auto-polling).")
    p_paste.add_argument("--json", action="store_true", help="Output JSON summary.")
    p_paste.set_defaults(func=cmd_paste)

    p_list = sub.add_parser("list", help="Search and list persisted listings.")
    p_list.add_argument("-q", "--query", help="Search title, notes, area, or source.")
    p_list.add_argument("--status", choices=("all",) + VALID_STATUSES, default="all")
    p_list.add_argument("--source", default="all")
    p_list.add_argument("--area", help="Filter by coarse area substring.")
    p_list.add_argument("--favorites", action="store_true", help="Show favorites only.")
    p_list.add_argument("--hide-archived", action="store_true", help="Exclude archived listings.")
    p_list.add_argument(
        "--sort",
        choices=("recent", "newest_listed", "price_asc", "price_desc", "title", "favorites"),
        default="recent",
    )
    p_list.add_argument("--json", action="store_true", help="Output JSON array.")
    p_list.set_defaults(func=cmd_list)

    p_upd = sub.add_parser("update", help="Update status, favorite, notes, price, or area on a listing.")
    p_upd.add_argument("id", type=int, help="Listing ID.")
    p_upd.add_argument("--status", choices=VALID_STATUSES)
    fav_group = p_upd.add_mutually_exclusive_group()
    fav_group.add_argument("--favorite", dest="favorite", action="store_const", const=True)
    fav_group.add_argument("--unfavorite", dest="favorite", action="store_const", const=False)
    p_upd.add_argument("--notes")
    p_upd.add_argument("--price")
    p_upd.add_argument("--currency")
    p_upd.add_argument("--area")
    p_upd.add_argument("--json", action="store_true")
    p_upd.set_defaults(func=cmd_update)

    p_dig = sub.add_parser("digest", help="Generate a concise digest.")
    p_dig.add_argument("--since", help="Start date YYYY-MM-DD (default: 7 days ago).")
    p_dig.add_argument("--include-archived", action="store_true")
    p_dig.add_argument("--json", action="store_true", help="Output JSON digest.")
    p_dig.set_defaults(func=cmd_digest)

    p_wl = sub.add_parser("watchlists", help="Manage saved named local watchlists (ZIP/radius/keywords/price cap).")
    wl_sub = p_wl.add_subparsers(dest="wl_action", required=True)
    wl_list = wl_sub.add_parser("list", help="List saved watchlists.")
    wl_list.add_argument("--json", action="store_true")
    wl_demo = wl_sub.add_parser("load-demo", help="Load synthetic fictional watchlists.")
    _ = wl_demo
    wl_add = wl_sub.add_parser("add", help="Add a saved named watchlist.")
    wl_add.add_argument("--name", required=True)
    wl_add.add_argument("--region", default="")
    wl_add.add_argument("--country", default="")
    wl_add.add_argument("--postal-code", default="")
    wl_add.add_argument("--radius")
    wl_add.add_argument("--radius-unit", choices=VALID_RADIUS_UNITS, default="mi")
    wl_add.add_argument("--keywords", default="")
    wl_add.add_argument("--max-price", default="")
    wl_add.add_argument("--currency", default="")
    wl_add.add_argument("--source", default="")
    wl_add.add_argument("--interval", type=int, default=60)
    wl_add.add_argument("--json", action="store_true")
    wl_del = wl_sub.add_parser("delete", help="Delete a watchlist by ID.")
    wl_del.add_argument("id", type=int)
    p_wl.set_defaults(func=cmd_watchlists)

    p_src = sub.add_parser("sources", help="Show source freshness and design-only scheduled refresh plan.")
    p_src.add_argument("--json", action="store_true")
    p_src.set_defaults(func=cmd_sources)

    p_ref = sub.add_parser("refresh", help="Run the offline SYNTHETIC eBay Browse fake or print the refresh plan.")
    p_ref.add_argument("--snapshot", choices=("initial", "update"), default="initial")
    p_ref.add_argument("--watchlist", type=int)
    p_ref.add_argument("--simulate-failures", type=int, default=0)
    p_ref.add_argument("--plan", action="store_true", help="Print scheduled refresh plan only.")
    p_ref.set_defaults(func=cmd_refresh)

    p_srv = sub.add_parser("serve", help="Run the localhost-only web UI.")
    p_srv.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1).")
    p_srv.add_argument("--port", type=int, default=8765, help="Port (default: 8765).")
    p_srv.set_defaults(func=cmd_serve)

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.db is None:
        args.db = str(DEFAULT_DEMO_DB_PATH if args.command == "demo" else DEFAULT_DB_PATH)
    return int(args.func(args))
