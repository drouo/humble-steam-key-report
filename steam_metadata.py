"""Look up public Steam Store metadata using Humble game titles."""

import re
import unicodedata
from html import unescape

import requests


_STORE_URL = "https://store.steampowered.com/"
_MODES_RE = re.compile(r"single[- ]player|multi[- ]?player|co-op|pvp|mmo|split screen", re.I)
_TAGS_RE = re.compile(r"<[^>]+>")


def _normalize(title):
    # Keep punctuation and edition words so similarly named listings stay distinct.
    title = unicodedata.normalize("NFKC", title.replace("™", "").replace("®", ""))
    return " ".join(title.casefold().split())


def _result(status, app_id=None, app_type="", genres=None, modes=None, summary=""):
    return {
        "status": status,
        "app_id": app_id,
        "app_type": app_type,
        "genres": genres or [],
        "modes": modes or [],
        "summary": summary,
    }


def _descriptions(entries):
    if not isinstance(entries, list):
        return []
    return list(dict.fromkeys(
        item["description"] for item in entries
        if isinstance(item, dict) and isinstance(item.get("description"), str) and item["description"]
    ))


class SteamMetadata:
    """An unauthenticated lookup client. The caller owns the title cache."""

    def __init__(self, get=None, country="US"):
        self._get = get if get is not None else requests.Session().get
        self._country = country
        self._rate_limited = False

    def _json(self, endpoint, **params):
        response = self._get(
            _STORE_URL + endpoint, params={"l": "english", "cc": self._country, **params}, timeout=15,
        )
        if response.status_code == 429:
            self._rate_limited = True
        response.raise_for_status()
        return response.json()

    def lookup(self, title, app_id=None):
        """Return metadata for a unique exact title match in Steam search results."""
        normalized = _normalize(title)
        if not normalized:
            return _result("unmatched")
        if self._rate_limited:
            return _result("unavailable")
        if type(app_id) is not int or app_id <= 0:
            app_id, error = self._find_app(title, normalized)
            if error:
                return error
        try:
            details = self._json("api/appdetails/", appids=app_id)
        except (requests.RequestException, ValueError, TypeError):
            return _result("unavailable", app_id)

        record = details.get(str(app_id)) if isinstance(details, dict) else None
        if not isinstance(record, dict) or record.get("success") is not True:
            return _result("unavailable", app_id)
        data = record.get("data")
        if not isinstance(data, dict) or not isinstance(data.get("name"), str):
            return _result("unavailable", app_id)
        if _normalize(data["name"]) != normalized:
            return _result("unmatched")

        summary = data.get("short_description")
        if isinstance(summary, str):
            summary = " ".join(unescape(_TAGS_RE.sub(" ", summary)).split())
        app_type = data.get("type")
        price = data.get("price_overview")
        price = price.get("final_formatted") if isinstance(price, dict) else None
        result = _result(
            "matched", app_id,
            app_type=app_type if isinstance(app_type, str) else "",
            genres=_descriptions(data.get("genres")),
            modes=[description for description in _descriptions(data.get("categories"))
                   if _MODES_RE.search(description)],
            summary=summary if isinstance(summary, str) else "",
        )
        result["price"] = price if isinstance(price, str) and price else (
            "Free" if data.get("is_free") is True else ""
        )
        result["rating"] = self._rating(app_id)
        return result

    def _find_app(self, title, normalized):
        try:
            search = self._json("api/storesearch/", term=title)
            items = search.get("items") if isinstance(search, dict) else None
            if not isinstance(items, list):
                return None, _result("unavailable")
            matches = [item for item in items if isinstance(item, dict)
                       and isinstance(item.get("name"), str) and _normalize(item["name"]) == normalized]
            if not matches:
                return None, _result("unmatched")
            # A package with the same title as an app is still an ambiguous listing.
            identities = set()
            for item in matches:
                kind, app_id = item.get("type"), item.get("id")
                if type(app_id) is not int or (kind is not None and not isinstance(kind, str)):
                    return None, _result("unavailable")
                identities.add((kind, app_id))
            if len(identities) > 1:
                return None, _result("ambiguous")
            kind, app_id = identities.pop()
            if kind not in (None, "app") or app_id <= 0:
                return None, _result("unmatched", app_type=kind or "")
            return app_id, None
        except (requests.RequestException, ValueError, TypeError):
            return None, _result("unavailable")

    def _rating(self, app_id):
        try:
            reviews = self._json(
                f"appreviews/{app_id}", json=1, language="all",
                purchase_type="steam", num_per_page=0,
            )
        except (requests.RequestException, ValueError, TypeError):
            return ""
        summary = reviews.get("query_summary") if isinstance(reviews, dict) else None
        if not isinstance(summary, dict):
            return ""
        positive, total = summary.get("total_positive"), summary.get("total_reviews")
        if type(positive) is int and type(total) is int and 0 <= positive <= total and total:
            return f"{positive / total:.0%} positive ({total:,} reviews)"
        return ""
