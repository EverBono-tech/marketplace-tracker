"""Verify the fictional demo through the documented CLI on a fresh database."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
SINCE = "2026-12-20"
EXPECTED_TOTALS = {
    "active_listings": 17,
    "new_nearby_confirmed": 3,
    "new_nearby_distance_unknown": 13,
    "price_drops": 4,
    "other_price_changes": 1,
    "watching": 4,
    "sources_total": 6,
    "sources_stale": 0,
    "with_unknowns": 13,
}


def main() -> None:
    with TemporaryDirectory(prefix="marketplace-smoke-") as directory:
        database = Path(directory) / "demo.db"
        command = [sys.executable, "-X", "utf8", "-m", "marketplace_tracker", "--db", str(database)]
        subprocess.run(
            [*command, "demo", "--with-watchlists", "--since", SINCE],
            cwd=ROOT,
            check=True,
        )
        result = subprocess.run(
            [*command, "digest", "--since", SINCE, "--json"],
            cwd=ROOT,
            check=True,
            stdout=subprocess.PIPE,
            encoding="utf-8",
        )
        totals = json.loads(result.stdout)["totals"]

    actual = {key: totals.get(key) for key in EXPECTED_TOTALS}
    if actual != EXPECTED_TOTALS:
        raise SystemExit(f"Unexpected demo digest totals:\nExpected: {EXPECTED_TOTALS}\nActual:   {actual}")
    print(f"Verified fictional demo digest totals: {actual}")


if __name__ == "__main__":
    main()
