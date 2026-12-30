import unittest
from unittest.mock import Mock

import requests

from steam_metadata import SteamMetadata


def _response(payload, status=200):
    response = Mock(status_code=status)
    response.json.return_value = payload
    if status >= 400:
        response.raise_for_status.side_effect = requests.HTTPError()
    return response


class TestSteamMetadata(unittest.TestCase):
    def test_unique_title_lookup(self):
        get = Mock(side_effect=[
            _response({"items": [{"name": "Copper Lantern", "id": 42, "type": "app"},
                                 {"name": "Copper Lantern 2", "id": 43, "type": "app"}]}),
            _response({"42": {"success": True, "data": {
                "name": "Copper Lantern", "type": "game", "short_description": "Explore <i>ruins</i> &amp; caves.",
                "price_overview": {"final_formatted": "$9.99"},
                "genres": [{"description": "Adventure"}],
                "categories": [{"description": "Single-player"}, {"description": "Online Co-op"},
                               {"description": "Steam Achievements"}],
            }}}),
            _response({"query_summary": {"total_positive": 90, "total_reviews": 100}}),
        ])
        self.assertEqual(SteamMetadata(get).lookup("copper  Lantern™"), {
            "status": "matched", "app_id": 42, "app_type": "game", "genres": ["Adventure"],
            "modes": ["Single-player", "Online Co-op"], "summary": "Explore ruins & caves.",
            "price": "$9.99", "rating": "90% positive (100 reviews)",
        })
        self.assertEqual(get.call_args_list[0].kwargs["params"],
                         {"term": "copper  Lantern™", "l": "english", "cc": "US"})
        self.assertEqual(get.call_args_list[1].kwargs["params"], {"appids": 42, "l": "english", "cc": "US"})

    def test_cached_app_refreshes_details_and_preserves_free_price_if_reviews_fail(self):
        get = Mock(side_effect=[
            _response({"42": {"success": True, "data": {"name": "Copper Lantern", "is_free": True}}}),
            _response({}, status=503),
        ])
        result = SteamMetadata(get).lookup("Copper Lantern", app_id=42)
        self.assertEqual(result["price"], "Free")
        self.assertEqual(result["rating"], "")
        self.assertTrue(get.call_args_list[0].args[0].endswith("/api/appdetails/"))

    def test_ignores_nonexact_title_and_flags_multiple_exact_listings(self):
        get = Mock(return_value=_response({"items": [
            {"name": "Copper Lantern", "id": 42, "type": "app"},
            {"name": "Copper Lantern", "id": 42, "type": "sub"},
        ]}))
        client = SteamMetadata(get)
        self.assertEqual(client.lookup("Copper Lantern: Deluxe")["status"], "unmatched")
        self.assertEqual(client.lookup("Copper Lantern")["status"], "ambiguous")
        self.assertEqual(get.call_count, 2)

    def test_rate_limit_skips_further_network_requests(self):
        get = Mock(return_value=_response({}, status=429))
        client = SteamMetadata(get)
        self.assertEqual(client.lookup("Copper Lantern")["status"], "unavailable")
        self.assertEqual(client.lookup("Another Game")["status"], "unavailable")
        get.assert_called_once()

    def test_failed_search_and_detail_remain_unavailable(self):
        get = Mock(side_effect=requests.Timeout())
        self.assertEqual(SteamMetadata(get).lookup("Copper Lantern")["status"], "unavailable")

        get = Mock(side_effect=[
            _response({"items": [{"name": "Copper Lantern", "id": 42}]}),
            _response({"42": {"success": False}}),
        ])
        result = SteamMetadata(get).lookup("Copper Lantern")
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["app_id"], 42)
