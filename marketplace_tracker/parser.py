"""Parsing, normalization, URL canonicalization, and privacy checks."""

from __future__ import annotations

import csv
import hashlib
import io
import re
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Optional
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from .models import DISALLOWED_PII_FIELDS, ListingInput, VALID_STATUSES

TRACKING_QUERY_PARAMS = frozenset(
    {
        "fbclid",
        "gclid",
        "dclid",
        "msclkid",
        "ref",
        "ref_src",
        "ref_url",
        "mc_cid",
        "mc_eid",
        "igsh",
        "igshid",
        "si",
        "spm",
        "share",
    }
)

CSV_HEADER_ALIASES = {
    "title": "title",
    "item": "title",
    "name": "title",
    "listing_title": "title",
    "source": "source",
    "platform": "source",
    "site": "source",
    "url": "url",
    "link": "url",
    "source_url": "url",
    "listing_url": "url",
    "price": "price",
    "asking_price": "price",
    "amount": "price",
    "currency": "currency",
    "curr": "currency",
    "area": "coarse_area",
    "coarse_area": "coarse_area",
    "neighborhood": "coarse_area",
    "region": "coarse_area",
    "city": "coarse_area",
    "location": "coarse_area",
    "listed_at": "listed_at",
    "listed": "listed_at",
    "listing_date": "listed_at",
    "posted": "listed_at",
    "posted_at": "listed_at",
    "posted_date": "listed_at",
    "seen_at": "seen_at",
    "seen": "seen_at",
    "seen_date": "seen_at",
    "observed_at": "seen_at",
    "status": "status",
    "favorite": "favorite",
    "favourite": "favorite",
    "followed": "favorite",
    "follow": "favorite",
    "notes": "notes",
    "note": "notes",
    "comments": "notes",
    "distance": "distance",
    "distance_value": "distance_value",
    "distance_unit": "distance_unit",
    "delivery_option": "delivery_option",
    "delivery_options": "delivery_option",
    "pickup": "delivery_option",
}

CURRENCY_PREFIXES = (
    ("CA$", "CAD"),
    ("C$", "CAD"),
    ("CAD$", "CAD"),
    ("US$", "USD"),
    ("USD$", "USD"),
    ("AU$", "AUD"),
    ("A$", "AUD"),
    ("NZ$", "NZD"),
    ("€", "EUR"),
    ("£", "GBP"),
    ("¥", "JPY"),
)

ISO_CURRENCIES = frozenset({"USD", "CAD", "EUR", "GBP", "AUD", "NZD", "JPY", "CHF", "SEK", "NOK", "DKK", "MXN"})

URL_RE = re.compile(r"https?://[^\s<>\"')]+", re.IGNORECASE)
ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
KV_LINE_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_ -]{0,24})\s*:\s*(.*)$")


def today_iso() -> str:
    return date.today().isoformat()


def normalize_text(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    cleaned = re.sub(r"\s+", " ", value.strip())
    return cleaned or None


def normalize_source(value: Optional[str]) -> Optional[str]:
    text = normalize_text(value)
    if not text:
        return None
    slug = re.sub(r"[^a-z0-9._-]+", "-", text.lower()).strip("-")
    if slug in {"facebook", "fb", "fb-marketplace", "facebook-marketplace", "facebook-mp"}:
        return "facebook-marketplace"
    return slug or None


def parse_distance(
    raw_distance: Optional[str],
    raw_unit: Optional[str] = None,
) -> tuple[Optional[float], Optional[str], Optional[str]]:
    """Parse an explicitly reported distance without ever inventing one."""
    text = normalize_text(raw_distance)
    unit_text = normalize_text(raw_unit)
    unit_norm: Optional[str] = None
    if unit_text:
        u = unit_text.lower()
        if u in {"mi", "mile", "miles"}:
            unit_norm = "mi"
        elif u in {"km", "kilometer", "kilometers", "kilometre", "kilometres"}:
            unit_norm = "km"
        else:
            return None, None, f"Unrecognized distance unit {unit_text!r}; kept distance unknown."

    if not text:
        return None, None, None

    match = re.fullmatch(
        r"(\d+(?:\.\d+)?)\s*(mi|mile|miles|km|kilometer|kilometers|kilometre|kilometres)?",
        text,
        re.IGNORECASE,
    )
    if not match:
        return None, None, f"Could not parse distance {text!r}; kept distance unknown."

    val = float(match.group(1))
    if val < 0:
        return None, None, f"Negative distance {text!r} ignored; kept distance unknown."

    matched_unit = match.group(2)
    if matched_unit:
        ml = matched_unit.lower()
        unit_norm = "mi" if ml.startswith("mi") else "km"
    if not unit_norm:
        return None, None, f"Distance {text!r} missing unit (mi/km); kept distance unknown."

    return round(val, 2), unit_norm, None


def normalize_postal_code(value: Optional[str]) -> Optional[str]:
    """Normalize a postal/ZIP code string without geocoding or hard-coded ZIP lists."""
    text = normalize_text(value)
    if not text:
        return None
    cleaned = text.upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9 -]{1,14}", cleaned):
        return None
    return cleaned


def normalize_key_token(value: Optional[str]) -> str:
    if not value:
        return ""
    tokens = re.findall(r"[a-z0-9]+", value.lower())
    return " ".join(tokens)


def normalize_date(value: Optional[str]) -> Optional[str]:
    text = normalize_text(value)
    if not text:
        return None
    match = ISO_DATE_RE.search(text)
    if not match:
        return None
    candidate = match.group(1)
    try:
        parsed = date.fromisoformat(candidate)
    except ValueError:
        return None
    return parsed.isoformat()


def normalize_status(value: Optional[str]) -> str:
    text = (value or "").strip().lower()
    if text in VALID_STATUSES:
        return text
    if text in {"watch", "saved", "tracking"}:
        return "watching"
    if text in {"interest", "interested", "maybe"}:
        return "considering"
    if text in {"pass", "skip", "skipped"}:
        return "passed"
    if text in {"archive", "closed", "gone"}:
        return "archived"
    return "new"


def parse_bool(value: Optional[str]) -> bool:
    if value is None:
        return False
    return value.strip().lower() in {"1", "true", "yes", "y", "fav", "favorite", "followed"}


def canonicalize_url(raw_url: Optional[str]) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Return (clean_url, canonical_url, warning). Accepts only http/https."""
    text = normalize_text(raw_url)
    if not text:
        return None, None, None
    # Trim trailing punctuation accidentally copied from prose.
    text = text.rstrip(".,;:")
    parsed = urlparse(text)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"} or not parsed.netloc:
        return None, None, f"Ignored unsafe or invalid URL: {text!r} (only http/https allowed)."

    hostname = (parsed.hostname or "").lower()
    if not hostname:
        return None, None, f"Ignored invalid URL without host: {text!r}."
    port = parsed.port
    default_port = (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    host_display = f"[{hostname}]" if ":" in hostname else hostname
    netloc = host_display if (port is None or default_port) else f"{host_display}:{port}"

    path = re.sub(r"/{2,}", "/", parsed.path or "/")
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")

    filtered_params = []
    for k, v in parse_qsl(parsed.query, keep_blank_values=False):
        kl = k.lower()
        if kl.startswith("utm_") or kl in TRACKING_QUERY_PARAMS:
            continue
        filtered_params.append((k, v))
    filtered_params.sort(key=lambda pair: (pair[0].lower(), pair[1]))
    query = urlencode(filtered_params)

    canonical = urlunparse((scheme, netloc, path, "", query, ""))
    return text, canonical, None


def parse_price(raw_price: Optional[str], raw_currency: Optional[str] = None) -> tuple[Optional[int], Optional[str], Optional[str]]:
    """Parse price text and optional currency without inventing missing currency."""
    currency = normalize_text(raw_currency)
    currency_norm = currency.upper() if currency else None
    if currency_norm and not re.fullmatch(r"[A-Z]{3}", currency_norm):
        warning_curr = f"Unrecognized currency code {currency!r}; kept as unknown."
        currency_norm = None
    else:
        warning_curr = None

    text = normalize_text(raw_price)
    if not text:
        return None, currency_norm, warning_curr

    lower = text.lower()
    if lower in {"free", "0", "$0", "0.00", "obo free"}:
        return 0, currency_norm, warning_curr

    inferred_currency: Optional[str] = None
    working = text

    # Check ISO currency codes present as whole words (e.g. "$120 CAD" or "USD 120").
    code_match = re.search(r"\b([A-Za-z]{3})\b", working)
    if code_match:
        token = code_match.group(1).upper()
        if token in ISO_CURRENCIES:
            inferred_currency = token
            working = working[: code_match.start()] + " " + working[code_match.end() :]

    # Check unambiguous symbol prefixes (e.g. "CA$45", "€90").
    if not inferred_currency:
        upper_work = working.upper()
        for prefix, code in CURRENCY_PREFIXES:
            if prefix in upper_work or prefix in working:
                inferred_currency = code
                break

    final_currency = currency_norm or inferred_currency

    if re.search(r"(?:^|[\s(])-(?:[A-Za-z]{0,3}[$€£¥])?\s*\d", working):
        return None, final_currency, f"Negative price {text!r} ignored; kept as unknown."

    num_match = re.search(r"(\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)", working)
    if not num_match:
        return None, final_currency, f"Could not parse price {text!r}; kept as unknown."

    cleaned_num = num_match.group(1).replace(",", "")
    try:
        dec = Decimal(cleaned_num)
    except InvalidOperation:
        return None, final_currency, f"Could not parse numeric price {text!r}; kept as unknown."
    if dec < 0:
        return None, final_currency, f"Negative price {text!r} ignored; kept as unknown."

    cents = int((dec * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return cents, final_currency, warning_curr


def compute_dedupe_keys(
    canonical_url: Optional[str],
    source: Optional[str],
    title: str,
    coarse_area: Optional[str],
) -> tuple[str, str]:
    """Return (dedupe_key, fallback_key) for reliable deduplication."""
    sig_material = f"{normalize_key_token(source)}|{normalize_key_token(title)}|{normalize_key_token(coarse_area)}"
    fallback_hash = hashlib.sha256(sig_material.encode("utf-8")).hexdigest()[:24]
    fallback_key = f"sig:{fallback_hash}"
    if canonical_url:
        url_hash = hashlib.sha256(canonical_url.encode("utf-8")).hexdigest()[:24]
        return f"url:{url_hash}", fallback_key
    return fallback_key, fallback_key


def _canonical_header(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")


def parse_csv_listings(csv_text: str, default_seen_at: Optional[str] = None) -> tuple[list[ListingInput], list[str], list[str]]:
    """Parse CSV content into ListingInput entries.

    Returns (entries, warnings, errors).
    """
    seen_default = normalize_date(default_seen_at) or today_iso()
    cleaned_text = csv_text.lstrip("\ufeff")
    reader = csv.DictReader(io.StringIO(cleaned_text))
    if not reader.fieldnames:
        return [], [], ["CSV is empty or missing a header row."]

    header_map: dict[str, str] = {}
    ignored_pii: list[str] = []
    warnings: list[str] = []
    errors: list[str] = []

    for raw_name in reader.fieldnames:
        if raw_name is None:
            continue
        norm = _canonical_header(raw_name)
        if norm in DISALLOWED_PII_FIELDS:
            ignored_pii.append(raw_name.strip())
            continue
        mapped = CSV_HEADER_ALIASES.get(norm)
        if mapped:
            header_map[raw_name] = mapped

    if ignored_pii:
        warnings.append(
            "Ignored personal/contact CSV column(s) for privacy: " + ", ".join(ignored_pii)
        )

    if "title" not in header_map.values():
        return [], warnings, ["CSV must include a 'title' column."]

    entries: list[ListingInput] = []
    for row_num, raw_row in enumerate(reader, start=2):
        # Skip completely empty rows.
        if not any((v or "").strip() for v in raw_row.values() if v is not None):
            continue

        row_warnings: list[str] = []
        mapped_row: dict[str, str] = {}
        for raw_col, target in header_map.items():
            val = raw_row.get(raw_col)
            if val is not None and val.strip() != "":
                mapped_row.setdefault(target, val.strip())

        title = normalize_text(mapped_row.get("title"))
        if not title:
            errors.append(f"Row {row_num}: missing title; skipped.")
            continue

        raw_url = mapped_row.get("url")
        clean_url, canonical_url, url_warn = canonicalize_url(raw_url)
        if url_warn:
            row_warnings.append(f"Row {row_num}: {url_warn}")

        price_cents, currency, price_warn = parse_price(mapped_row.get("price"), mapped_row.get("currency"))
        if price_warn:
            row_warnings.append(f"Row {row_num}: {price_warn}")

        listed_raw = mapped_row.get("listed_at")
        listed_at = normalize_date(listed_raw)
        if listed_raw and not listed_at:
            row_warnings.append(f"Row {row_num}: unrecognized listing date {listed_raw!r}; kept as unknown.")

        seen_raw = mapped_row.get("seen_at")
        seen_at = normalize_date(seen_raw) or seen_default
        if seen_raw and not normalize_date(seen_raw):
            row_warnings.append(f"Row {row_num}: unrecognized seen date {seen_raw!r}; used {seen_at}.")

        dist_val, dist_unit, dist_warn = parse_distance(
            mapped_row.get("distance_value") or mapped_row.get("distance"),
            mapped_row.get("distance_unit"),
        )
        if dist_warn:
            row_warnings.append(f"Row {row_num}: {dist_warn}")

        warnings.extend(row_warnings)
        entries.append(
            ListingInput(
                title=title,
                source=normalize_source(mapped_row.get("source")),
                url=clean_url,
                canonical_url=canonical_url,
                price_cents=price_cents,
                currency=currency,
                coarse_area=normalize_text(mapped_row.get("coarse_area")),
                listed_at=listed_at,
                seen_at=seen_at,
                status=normalize_status(mapped_row.get("status")),
                favorite=parse_bool(mapped_row.get("favorite")),
                notes=mapped_row.get("notes", "").strip(),
                origin="csv",
                data_kind="observed",
                distance_value=dist_val,
                distance_unit=dist_unit,
                delivery_option=normalize_text(mapped_row.get("delivery_option")),
                warnings=row_warnings,
            )
        )

    return entries, warnings, errors


def _split_paste_blocks(text: str) -> list[str]:
    """Split pasted text on standalone --- separators."""
    blocks = re.split(r"(?m)^\s*-{3,}\s*$", text.strip())
    return [b.strip() for b in blocks if b.strip()]


def parse_pasted_listings(text: str, default_seen_at: Optional[str] = None) -> tuple[list[ListingInput], list[str], list[str]]:
    """Parse one or more pasted listing blocks separated by `---`.

    Supports key:value lines and simple freeform snippets.
    Returns (entries, warnings, errors).
    """
    seen_default = normalize_date(default_seen_at) or today_iso()
    blocks = _split_paste_blocks(text)
    if not blocks:
        return [], [], ["Paste text is empty."]

    entries: list[ListingInput] = []
    warnings: list[str] = []
    errors: list[str] = []

    for idx, block in enumerate(blocks, start=1):
        data: dict[str, str] = {}
        ignored_pii: list[str] = []
        free_lines: list[str] = []
        row_warnings: list[str] = []

        for raw_line in block.splitlines():
            line = raw_line.strip()
            if not line:
                continue

            kv = KV_LINE_RE.match(line)
            if kv:
                raw_key, raw_val = kv.group(1).strip(), kv.group(2).strip()
                norm_key = _canonical_header(raw_key)
                if norm_key in DISALLOWED_PII_FIELDS:
                    ignored_pii.append(raw_key)
                    continue
                # Avoid treating URLs like "https://..." as key "https".
                if norm_key in {"http", "https"}:
                    free_lines.append(line)
                    continue
                mapped = CSV_HEADER_ALIASES.get(norm_key)
                if mapped:
                    if mapped == "notes" and data.get("notes"):
                        data["notes"] = f"{data['notes']}\n{raw_val}" if raw_val else data["notes"]
                    elif raw_val:
                        data[mapped] = raw_val
                    continue

            free_lines.append(line)

        if ignored_pii:
            row_warnings.append(
                f"Block {idx}: ignored personal/contact field(s) for privacy: " + ", ".join(ignored_pii)
            )

        # Pull URLs, price lines, and ISO dates out of freeform lines.
        remaining_notes: list[str] = []
        for line in free_lines:
            if "url" not in data:
                url_match = URL_RE.search(line)
                if url_match:
                    data["url"] = url_match.group(0)
                    remainder = (line[: url_match.start()] + " " + line[url_match.end() :]).strip()
                    if not remainder:
                        continue
                    line = remainder

            if "price" not in data and re.fullmatch(
                r"(?:free|(?:CA|US|AU|NZ)?\$\s*\d[\d,]*(?:\.\d{1,2})?(?:\s*[A-Za-z]{3})?|[€£¥]\s*\d[\d,]*(?:\.\d{1,2})?|\d[\d,]*(?:\.\d{1,2})?\s*(?:USD|CAD|EUR|GBP|AUD|NZD|JPY))",
                line,
                re.IGNORECASE,
            ):
                data["price"] = line
                continue

            if "title" not in data:
                data["title"] = line
                continue

            remaining_notes.append(line)

        if remaining_notes:
            extra = " ".join(remaining_notes)
            data["notes"] = f"{data['notes']}\n{extra}".strip() if data.get("notes") else extra

        title = normalize_text(data.get("title"))
        if not title:
            errors.append(f"Block {idx}: could not determine a listing title; skipped.")
            warnings.extend(row_warnings)
            continue

        clean_url, canonical_url, url_warn = canonicalize_url(data.get("url"))
        if url_warn:
            row_warnings.append(f"Block {idx}: {url_warn}")

        price_cents, currency, price_warn = parse_price(data.get("price"), data.get("currency"))
        if price_warn:
            row_warnings.append(f"Block {idx}: {price_warn}")

        listed_raw = data.get("listed_at")
        listed_at = normalize_date(listed_raw)
        if listed_raw and not listed_at:
            row_warnings.append(f"Block {idx}: unrecognized listing date {listed_raw!r}; kept as unknown.")

        seen_raw = data.get("seen_at")
        seen_at = normalize_date(seen_raw) or seen_default
        if seen_raw and not normalize_date(seen_raw):
            row_warnings.append(f"Block {idx}: unrecognized seen date {seen_raw!r}; used {seen_at}.")

        dist_val, dist_unit, dist_warn = parse_distance(
            data.get("distance_value") or data.get("distance"),
            data.get("distance_unit"),
        )
        if dist_warn:
            row_warnings.append(f"Block {idx}: {dist_warn}")

        warnings.extend(row_warnings)
        entries.append(
            ListingInput(
                title=title,
                source=normalize_source(data.get("source")),
                url=clean_url,
                canonical_url=canonical_url,
                price_cents=price_cents,
                currency=currency,
                coarse_area=normalize_text(data.get("coarse_area")),
                listed_at=listed_at,
                seen_at=seen_at,
                status=normalize_status(data.get("status")),
                favorite=parse_bool(data.get("favorite")),
                notes=data.get("notes", "").strip(),
                origin="paste",
                data_kind="observed",
                distance_value=dist_val,
                distance_unit=dist_unit,
                delivery_option=normalize_text(data.get("delivery_option")),
                warnings=row_warnings,
            )
        )

    return entries, warnings, errors
