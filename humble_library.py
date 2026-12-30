"""Parsing for the redesigned (November 2026) Humble Bundle library.

Standard library only. No network access, no browser code: the caller supplies
the request function to fetch_library.
"""

import csv
import json
import re
from datetime import datetime, timezone

UNDEFINED = "$undefined"

# Row format: "<row id>:<json payload>" per line.
_ROW_RE = re.compile(r"^[0-9a-fA-F-]+:(?P<payload>.*)$")

# createServerReference)("<id>", ..., "actionName") or createServerReference("<id>", ..., "actionName")
_ACTION_RE = re.compile(
    r'createServerReference\)?\("([0-9a-fA-F]+)"[^)]*?,"(?P<name>[A-Za-z_][A-Za-z0-9_]*)"\)'
)


class HumbleFormatError(Exception):
    """The response was not in the expected format. Messages never contain
    response text, because that text holds game keys."""


class StaleActionError(Exception):
    """The server action id is outdated (HTTP 409)."""


def _is_undefined(value):
    return value is None or value == UNDEFINED


def _clean(value):
    return None if value == UNDEFINED else value


def _get(mapping, name, default=None):
    if not isinstance(mapping, dict):
        return default
    value = mapping.get(name, default)
    return _clean(value)


def _parse_iso(value):
    """Parse an ISO-8601 UTC datetime like 2027-01-05T18:00:00.000Z.
    Returns an aware datetime, or None when missing or unparseable."""
    if _is_undefined(value):
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _find_data_row(text):
    """Return the payload of the row whose JSON is an object with a 'results'
    list. The row id is not used to identify the row. Returns None when no
    usable row exists."""
    if not isinstance(text, str):
        return None
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        # A row is "<row id>:<json>". Try to strip the prefix; if that fails,
        # try the whole line as JSON.
        payload = None
        colon = line.find(":")
        if colon > 0:
            prefix = line[:colon]
            if re.fullmatch(r"[0-9a-fA-F-]+", prefix):
                payload = line[colon + 1:]
        if payload is None:
            payload = line
        try:
            data = json.loads(payload)
        except (ValueError, TypeError):
            continue
        if isinstance(data, dict) and isinstance(data.get("results"), list):
            return data
    return None


def parse_page(text):
    """Parse one library page response.

    Returns {"items": [...], "page": n, "total_pages": n, "total_docs": n}.
    Raises HumbleFormatError when there is no usable row or success isn't true.
    """
    data = _find_data_row(text)
    if data is None:
        raise HumbleFormatError("no usable row with a results list")

    if data.get("success") is not True:
        raise HumbleFormatError("success is not true")

    pagination = data.get("pagination")
    if not isinstance(pagination, dict):
        raise HumbleFormatError("pagination is missing")

    try:
        page = int(pagination["page"])
        total_pages = int(pagination["totalPages"])
        total_docs = int(pagination["totalDocs"])
    except (KeyError, TypeError, ValueError):
        raise HumbleFormatError("pagination fields are missing or not numbers")

    items = []
    for item in data["results"]:
        if isinstance(item, dict):
            items.append(item)
        else:
            raise HumbleFormatError("item in results is not an object")

    return {
        "items": items,
        "page": page,
        "total_pages": total_pages,
        "total_docs": total_docs,
    }


def _key_fields(key, now):
    """Build the flat dict for one key. Returns None for unusable keys."""
    if not isinstance(key, dict):
        return None

    key_id = _get(key, "id")
    if _is_undefined(key_id) or not isinstance(key_id, str) or not key_id:
        return None

    redeemed_at = _parse_iso(_get(key, "redeemedAt"))
    redemption_data = _get(key, "redemptionData")
    key_formatted = None
    if isinstance(redemption_data, dict):
        key_formatted = _clean(_get(redemption_data, "keyFormatted"))
    is_revealed = (isinstance(key_formatted, str) and bool(key_formatted.strip())) or redeemed_at is not None

    unavailable_after = _parse_iso(_get(key, "unavailableAfter"))
    unavailable_before = _parse_iso(_get(key, "unavailableBefore"))
    expired_flag = bool(_get(key, "expired"))
    is_expired = (not is_revealed) and (expired_flag or (
        unavailable_after is not None and unavailable_after < now
    ))

    entry = {
        "key_id": key_id,
        "content_id": "",  # filled by the caller
        "human_name": _get(key, "title") or "",
        "bundle": "",  # filled by the caller
        "key_type_human_name": _get(key, "type") if not _is_undefined(_get(key, "type")) and _get(key, "type") else "unknown",
        "is_revealed": bool(is_revealed),
        "is_gift": _get(key, "giftStatus") == "gifted",
        "is_expired": bool(is_expired),
        "expires": _get(key, "unavailableAfter") if not _is_undefined(_get(key, "unavailableAfter")) else "",
        "out_of_stock": bool(_get(key, "outOfStock")),
        "redeemable": _get(key, "redeemable"),
        "not_yet_available": unavailable_before is not None and now < unavailable_before,
    }
    if key_formatted is not None:
        entry["redeemed_key_val"] = key_formatted
    return entry


def keys_from_items(items, now=None):
    """Flatten items into one list of key dicts, in order, each key id once.

    now is a UTC datetime (default: current time). Fields not shown in the
    spec (like steam_ownership) are not set here.
    """
    if now is None:
        now = datetime.now(timezone.utc)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    result = []
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        content_id = _get(item, "id") or ""
        bundle = _get(item, "subTitle") or ""
        entitlements = _get(item, "entitlements")
        if not isinstance(entitlements, dict):
            continue
        keys = entitlements.get("keys")
        if not isinstance(keys, list):
            continue
        for key in keys:
            entry = _key_fields(key, now)
            if entry is None:
                continue
            entry["content_id"] = content_id
            entry["bundle"] = bundle
            if entry["key_id"] in seen:
                continue
            seen.add(entry["key_id"])
            result.append(entry)
    return result


def group_titles(items):
    """Titles of all entitlement-group items, in order."""
    titles = []
    for item in items:
        if isinstance(item, dict) and _get(item, "itemType") == "entitlement-group":
            title = _get(item, "title")
            if title:
                titles.append(title)
    return titles


def find_action_id(js_text, name):
    """Return the id for exactly the action name, or None. One file can hold
    several actions; one name can be the start of another."""
    if not isinstance(js_text, str):
        return None
    for match in _ACTION_RE.finditer(js_text):
        if match.group("name") == name:
            return match.group(1)
    return None


def fetch_library(post, action_id, page_size=200):
    """Get all pages and return all items. post(fields, action_id) does the
    request and returns (status, text)."""
    first_text = _post_page(post, action_id, 1, page_size)
    first = parse_page(first_text)
    total_pages = first["total_pages"]
    total_docs = first["total_docs"]
    if first["page"] != 1 or total_pages < 0 or total_docs < 0 or (total_docs and not total_pages):
        raise HumbleFormatError("invalid pagination on the first page")
    all_items = list(first["items"])

    for page in range(2, total_pages + 1):
        text = _post_page(post, action_id, page, page_size)
        data = parse_page(text)
        if data["page"] != page:
            raise HumbleFormatError("library returned a different page than requested")
        if data["total_pages"] != total_pages or data["total_docs"] != total_docs:
            raise HumbleFormatError("library pagination changed during the scan")
        all_items.extend(data["items"])

    if len(all_items) != total_docs:
        raise HumbleFormatError(
            "item count %d does not match total_docs %d" % (len(all_items), total_docs)
        )
    item_ids = set()
    for item in all_items:
        item_id = _get(item, "id")
        if not isinstance(item_id, str) or not item_id:
            raise HumbleFormatError("library item is missing its id")
        if item_id in item_ids:
            raise HumbleFormatError("library returned a duplicate item during the scan")
        item_ids.add(item_id)
    return all_items


def _post_page(post, action_id, page, page_size):
    fields = [
        ("_1_requestId", "1"),
        ("_1_query", ""),
        ("_1_sort", "mostRecent"),
        ("_1_cursor", str(page_size * page)),
        ("_1_page", str(page)),
        ("_1_limit", str(page_size)),
        ("_1_hideRevealed", "false"),
        ("_1_hideExpired", "false"),
        ("_1_dateExpires", ""),
        ("0", json.dumps([{
            "results": [],
            "pagination": {"page": 1, "totalPages": 1, "totalDocs": 0},
            "success": True,
        }, "$K1"], separators=(",", ":"))),
    ]
    status, text = post(fields, action_id)
    if status == 409:
        raise StaleActionError("action id is outdated")
    if status != 200:
        raise HumbleFormatError("unexpected HTTP status %s" % status)
    return text


def write_csv(keys, path):
    """Write keys to path as utf-8-sig CSV with the standard columns.
    Missing fields stay empty."""
    columns = [
        "human_name", "redeemed_key_val", "is_gift", "key_type_human_name",
        "is_expired", "steam_ownership", "expires", "bundle",
    ]
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for entry in keys:
            row = {}
            for column in columns:
                value = entry.get(column)
                if value is None:
                    value = ""
                elif isinstance(value, bool):
                    value = str(value)
                row[column] = value
            writer.writerow(row)
