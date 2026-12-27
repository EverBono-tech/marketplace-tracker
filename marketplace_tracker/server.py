"""Localhost-only HTTP server and JSON API for Marketplace Tracker."""

from __future__ import annotations

import json
import mimetypes
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, urlparse

from .db import DEFAULT_DB_PATH, TrackerDB
from .digest import generate_digest, render_digest_markdown
from .parser import parse_csv_listings, parse_pasted_listings
from .providers import (
    EBAY_BROWSE_FILTERS_DOC_URL,
    LocalPickupQuery,
    SyntheticEbayBrowseProvider,
    build_refresh_plan,
    compute_source_freshness,
    run_provider_refresh,
)

WEB_DIR = Path(__file__).resolve().parent / "web"
FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"
MAX_BODY_BYTES = 2 * 1024 * 1024

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self'; "
        "script-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


class TrackerHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer bound to a TrackerDB path."""

    allow_reuse_address = True

    def __init__(self, server_address: tuple[str, int], db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        super().__init__(server_address, TrackerRequestHandler)


class TrackerRequestHandler(BaseHTTPRequestHandler):
    """Serves static local UI assets and JSON API endpoints."""

    server: TrackerHTTPServer

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_headers(self, status: int, content_type: str, length: int) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        for k, v in SECURITY_HEADERS.items():
            self.send_header(k, v)
        self.end_headers()

    def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(payload).encode("utf-8")
        self._send_headers(status, "application/json; charset=utf-8", len(body))
        self.wfile.write(body)

    def _send_error_json(self, message: str, status: int = HTTPStatus.BAD_REQUEST) -> None:
        self._send_json({"error": message}, status=status)

    def _read_json_body(self) -> dict[str, Any]:
        raw_len = self.headers.get("Content-Length")
        if not raw_len:
            return {}
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise ValueError("Invalid Content-Length header.") from exc
        if length < 0 or length > MAX_BODY_BYTES:
            raise ValueError("Request body too large.")
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Request body must be valid JSON.") from exc
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object.")
        return data

    def _check_same_origin(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        parsed_origin = urlparse(origin)
        host = parsed_origin.hostname or ""
        return parsed_origin.scheme in {"http", "https"} and host in {"127.0.0.1", "localhost", "::1"}

    def _serve_static(self, rel_path: str) -> None:
        target = (WEB_DIR / rel_path).resolve()
        try:
            target.relative_to(WEB_DIR.resolve())
        except ValueError:
            self._send_error_json("Not found.", HTTPStatus.NOT_FOUND)
            return
        if not target.is_file():
            self._send_error_json("Not found.", HTTPStatus.NOT_FOUND)
            return
        mime, _ = mimetypes.guess_type(str(target))
        content_type = mime or "application/octet-stream"
        if content_type.startswith("text/") or content_type == "application/javascript":
            content_type += "; charset=utf-8"
        data = target.read_bytes()
        self._send_headers(HTTPStatus.OK, content_type, len(data))
        self.wfile.write(data)

    def _parse_resource_id(self, path: str, resource: str) -> Optional[int]:
        parts = path.strip("/").split("/")
        if len(parts) == 3 and parts[0] == "api" and parts[1] == resource:
            try:
                return int(parts[2])
            except ValueError:
                return None
        return None

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path in {"/", "/index.html"}:
            self._serve_static("index.html")
            return
        if path in {"/styles.css", "/app.js"}:
            self._serve_static(path.lstrip("/"))
            return

        if path == "/api/health":
            self._send_json({"ok": True, "db": str(self.server.db_path)})
            return

        if path == "/api/meta":
            with TrackerDB(self.server.db_path) as db:
                meta = db.list_facets()
                meta["ebay_doc_url"] = EBAY_BROWSE_FILTERS_DOC_URL
                self._send_json(meta)
            return

        if path == "/api/listings":
            query = qs.get("q", [None])[0]
            status = qs.get("status", ["all"])[0]
            source = qs.get("source", ["all"])[0]
            area = qs.get("area", [None])[0]
            favorites_only = qs.get("favorites", ["0"])[0] in {"1", "true", "yes"}
            include_archived = qs.get("include_archived", ["1"])[0] not in {"0", "false", "no"}
            sort = qs.get("sort", ["recent"])[0]
            with TrackerDB(self.server.db_path) as db:
                items = db.list_listings(
                    query=query,
                    status=status,
                    source=source,
                    area=area,
                    favorites_only=favorites_only,
                    include_archived=include_archived,
                    sort=sort,
                )
            self._send_json({"listings": items, "count": len(items)})
            return

        listing_id = self._parse_resource_id(path, "listings")
        if listing_id is not None:
            with TrackerDB(self.server.db_path) as db:
                item = db.get_listing(listing_id)
            if item is None:
                self._send_error_json("Listing not found.", HTTPStatus.NOT_FOUND)
            else:
                self._send_json(item)
            return

        if path == "/api/watchlists":
            with TrackerDB(self.server.db_path) as db:
                self._send_json({"watchlists": db.list_watchlists()})
            return

        wl_id = self._parse_resource_id(path, "watchlists")
        if wl_id is not None:
            with TrackerDB(self.server.db_path) as db:
                wl = db.get_watchlist(wl_id)
            if wl is None:
                self._send_error_json("Watchlist not found.", HTTPStatus.NOT_FOUND)
            else:
                self._send_json(wl)
            return

        if path == "/api/sources":
            with TrackerDB(self.server.db_path) as db:
                raw_statuses = db.list_source_statuses()
                sources = [compute_source_freshness(row) for row in raw_statuses]
                plan = build_refresh_plan(db.list_watchlists(), raw_statuses)
            self._send_json(
                {
                    "sources": sources,
                    "refresh_plan": plan,
                    "ebay_doc_url": EBAY_BROWSE_FILTERS_DOC_URL,
                }
            )
            return

        if path == "/api/digest":
            since = qs.get("since", [None])[0]
            include_archived = qs.get("include_archived", ["0"])[0] in {"1", "true", "yes"}
            with TrackerDB(self.server.db_path) as db:
                digest = generate_digest(db, since=since, include_archived=include_archived)
            digest["markdown"] = render_digest_markdown(digest)
            self._send_json(digest)
            return

        self._send_error_json("Not found.", HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:  # noqa: N802
        if not self._check_same_origin():
            self._send_error_json("Cross-origin mutation rejected.", HTTPStatus.FORBIDDEN)
            return

        parsed = urlparse(self.path)
        path = parsed.path

        try:
            body = self._read_json_body()
        except ValueError as exc:
            self._send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/import/paste":
            text = str(body.get("text") or "")
            seen_at = body.get("seen_at")
            entries, warnings, errors = parse_pasted_listings(text, default_seen_at=str(seen_at) if seen_at else None)
            with TrackerDB(self.server.db_path) as db:
                summary = db.import_batch(entries)
            summary.skipped = len(errors)
            result = summary.to_dict()
            result["warnings"] = warnings + result["warnings"]  # type: ignore[operator]
            result["errors"] = errors + result["errors"]  # type: ignore[operator]
            self._send_json(result, HTTPStatus.OK if (entries or not errors) else HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/import/facebook-manual":
            text = str(body.get("text") or "")
            seen_at = body.get("seen_at")
            entries, warnings, errors = parse_pasted_listings(text, default_seen_at=str(seen_at) if seen_at else None)
            for entry in entries:
                entry.source = "facebook-marketplace"
                entry.origin = "facebook_manual"
                entry.data_kind = "observed"
            with TrackerDB(self.server.db_path) as db:
                summary = db.import_batch(entries)
            summary.skipped = len(errors)
            result = summary.to_dict()
            result["integration_mode"] = "manual-only"
            result["warnings"] = warnings + result["warnings"]  # type: ignore[operator]
            result["errors"] = errors + result["errors"]  # type: ignore[operator]
            self._send_json(result, HTTPStatus.OK if (entries or not errors) else HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/import/csv":
            csv_text = str(body.get("csv") or "")
            seen_at = body.get("seen_at")
            entries, warnings, errors = parse_csv_listings(csv_text, default_seen_at=str(seen_at) if seen_at else None)
            with TrackerDB(self.server.db_path) as db:
                summary = db.import_batch(entries)
            summary.skipped = len(errors)
            result = summary.to_dict()
            result["warnings"] = warnings + result["warnings"]  # type: ignore[operator]
            result["errors"] = errors + result["errors"]  # type: ignore[operator]
            self._send_json(result, HTTPStatus.OK if (entries or not errors) else HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/watchlists":
            try:
                with TrackerDB(self.server.db_path) as db:
                    wl = db.create_watchlist(body)
            except ValueError as exc:
                self._send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
                return
            self._send_json(wl, HTTPStatus.CREATED)
            return

        if path == "/api/watchlists/demo":
            wl_path = FIXTURES_DIR / "synthetic_watchlists.json"
            payload = json.loads(wl_path.read_text(encoding="utf-8"))
            created = []
            with TrackerDB(self.server.db_path) as db:
                existing_names = {w["name"] for w in db.list_watchlists()}
                for raw in payload.get("watchlists", []):
                    if raw["name"] not in existing_names:
                        created.append(db.create_watchlist(raw))
                all_wls = db.list_watchlists()
            self._send_json({"created": len(created), "watchlists": all_wls})
            return

        if path == "/api/providers/ebay-synthetic/refresh":
            snapshot = str(body.get("snapshot") or "initial")
            try:
                sim_failures = int(body.get("simulate_failures") or 0)
            except (TypeError, ValueError):
                self._send_error_json("simulate_failures must be an integer.", HTTPStatus.BAD_REQUEST)
                return
            watchlist_id = body.get("watchlist_id")

            with TrackerDB(self.server.db_path) as db:
                wls = db.list_watchlists(enabled_only=True)
                if watchlist_id is not None:
                    wls = [w for w in wls if w["id"] == int(watchlist_id)]
                if not wls:
                    self._send_error_json(
                        "No enabled watchlists found. Add a watchlist or load synthetic watchlists first.",
                        HTTPStatus.BAD_REQUEST,
                    )
                    return

                results = []
                for wl in wls:
                    if not wl.get("country") or not wl.get("postal_code") or not wl.get("radius"):
                        results.append(
                            {
                                "watchlist_id": wl["id"],
                                "watchlist_name": wl["name"],
                                "ok": False,
                                "skipped": "Watchlist needs country, postal_code, and radius.",
                            }
                        )
                        continue
                    q = LocalPickupQuery(
                        country=wl["country"],
                        postal_code=wl["postal_code"],
                        radius=float(wl["radius"]),
                        radius_unit=wl["radius_unit"],
                        keywords=wl.get("keywords") or "",
                    )
                    provider = SyntheticEbayBrowseProvider(
                        snapshot=snapshot,
                        simulate_failures=sim_failures,
                    )
                    res = run_provider_refresh(db, provider, q, watchlist_id=wl["id"])
                    results.append({"watchlist_id": wl["id"], "watchlist_name": wl["name"], **res})

            self._send_json({"provider": "ebay-browse-synthetic", "is_synthetic": True, "results": results})
            return

        if path == "/api/demo":
            batch1 = FIXTURES_DIR / "sample_listings.csv"
            batch2 = FIXTURES_DIR / "sample_listings_update.csv"
            paste_file = FIXTURES_DIR / "sample_paste.txt"
            totals = {"inserted": 0, "updated": 0, "duplicates": 0, "price_changes": 0, "skipped": 0}
            warnings: list[str] = []
            errors: list[str] = []
            with TrackerDB(self.server.db_path) as db:
                for p in (batch1, batch2):
                    if p.exists():
                        e, w, err = parse_csv_listings(p.read_text(encoding="utf-8-sig"))
                        s = db.import_batch(e)
                        totals["inserted"] += s.inserted
                        totals["updated"] += s.updated
                        totals["duplicates"] += s.duplicates
                        totals["price_changes"] += s.price_changes
                        totals["skipped"] += len(err)
                        warnings.extend(w + s.warnings)
                        errors.extend(err + s.errors)
                if paste_file.exists():
                    e, w, err = parse_pasted_listings(paste_file.read_text(encoding="utf-8-sig"))
                    s = db.import_batch(e)
                    totals["inserted"] += s.inserted
                    totals["updated"] += s.updated
                    totals["duplicates"] += s.duplicates
                    totals["price_changes"] += s.price_changes
                    totals["skipped"] += len(err)
                    warnings.extend(w + s.warnings)
                    errors.extend(err + s.errors)
            self._send_json({**totals, "warnings": warnings, "errors": errors})
            return

        self._send_error_json("Not found.", HTTPStatus.NOT_FOUND)

    def do_PATCH(self) -> None:  # noqa: N802
        if not self._check_same_origin():
            self._send_error_json("Cross-origin mutation rejected.", HTTPStatus.FORBIDDEN)
            return
        parsed = urlparse(self.path)
        listing_id = self._parse_resource_id(parsed.path, "listings")
        if listing_id is not None:
            try:
                patch = self._read_json_body()
                with TrackerDB(self.server.db_path) as db:
                    updated = db.update_listing(listing_id, patch)
            except ValueError as exc:
                self._send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
                return
            if updated is None:
                self._send_error_json("Listing not found.", HTTPStatus.NOT_FOUND)
                return
            self._send_json(updated)
            return

        wl_id = self._parse_resource_id(parsed.path, "watchlists")
        if wl_id is not None:
            try:
                patch = self._read_json_body()
                with TrackerDB(self.server.db_path) as db:
                    updated = db.update_watchlist(wl_id, patch)
            except ValueError as exc:
                self._send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
                return
            if updated is None:
                self._send_error_json("Watchlist not found.", HTTPStatus.NOT_FOUND)
                return
            self._send_json(updated)
            return

        self._send_error_json("Not found.", HTTPStatus.NOT_FOUND)

    def do_DELETE(self) -> None:  # noqa: N802
        if not self._check_same_origin():
            self._send_error_json("Cross-origin mutation rejected.", HTTPStatus.FORBIDDEN)
            return
        parsed = urlparse(self.path)
        listing_id = self._parse_resource_id(parsed.path, "listings")
        if listing_id is not None:
            with TrackerDB(self.server.db_path) as db:
                deleted = db.delete_listing(listing_id)
            if not deleted:
                self._send_error_json("Listing not found.", HTTPStatus.NOT_FOUND)
                return
            self._send_json({"deleted": True, "id": listing_id})
            return

        wl_id = self._parse_resource_id(parsed.path, "watchlists")
        if wl_id is not None:
            with TrackerDB(self.server.db_path) as db:
                deleted = db.delete_watchlist(wl_id)
            if not deleted:
                self._send_error_json("Watchlist not found.", HTTPStatus.NOT_FOUND)
                return
            self._send_json({"deleted": True, "id": wl_id})
            return

        self._send_error_json("Not found.", HTTPStatus.NOT_FOUND)


def create_server(db_path: Path | str = DEFAULT_DB_PATH, host: str = "127.0.0.1", port: int = 8765) -> TrackerHTTPServer:
    return TrackerHTTPServer((host, port), db_path)


def run_server(db_path: Path | str = DEFAULT_DB_PATH, host: str = "127.0.0.1", port: int = 8765) -> None:
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("For privacy, the local MVP server only binds to localhost (127.0.0.1, localhost, or ::1).")
    server = create_server(db_path=db_path, host=host, port=port)
    print(f"Marketplace Tracker running locally at http://{host}:{server.server_port}/")
    print(f"Database: {Path(db_path).resolve()}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
