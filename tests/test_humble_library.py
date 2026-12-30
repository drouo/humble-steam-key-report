import csv
import os
import tempfile
import unittest
from datetime import datetime, timezone

import humble_library as hl

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def _fixture(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as handle:
        return handle.read()


def _make_key(key_id, title="Game", key_type="steam", key_formatted=None,
              redeemed_at=None, gift="unassigned", expired=False,
              unavailable_after=None, out_of_stock=False):
    key = {
        "id": key_id,
        "title": title,
        "type": key_type,
        "redemptionData": {"keyFormatted": key_formatted},
        "redeemedAt": redeemed_at,
        "giftStatus": gift,
        "expired": expired,
        "unavailableAfter": unavailable_after,
        "outOfStock": out_of_stock,
    }
    return key


def _make_item(item_id, title="Item", sub_title="", item_type="content-entitlement",
               keys=None):
    return {
        "id": item_id,
        "title": title,
        "subTitle": sub_title,
        "itemType": item_type,
        "entitlements": {"keys": keys or [], "downloads": []},
    }


def _make_page(items, page=1, total_pages=1, total_docs=None, success=True):
    if total_docs is None:
        total_docs = len(items)
    payload = {
        "results": items,
        "pagination": {
            "page": page,
            "totalPages": total_pages,
            "totalDocs": total_docs,
        },
        "success": success,
    }
    return "0:{\"a\":\"$@1\"}\n1:" + json.dumps(payload)


import json


class TestParsePage(unittest.TestCase):
    def test_fixture_page_one(self):
        data = hl.parse_page(_fixture("library-page-1.txt"))
        self.assertEqual(data["page"], 1)
        self.assertEqual(data["total_pages"], 2)
        self.assertEqual(data["total_docs"], 7)
        self.assertEqual(len(data["items"]), 4)
        ids = [item["id"] for item in data["items"]]
        self.assertIn("item-0001", ids)
        self.assertIn("item-0004", ids)

    def test_fixture_page_two(self):
        data = hl.parse_page(_fixture("library-page-2.txt"))
        self.assertEqual(data["page"], 2)
        self.assertEqual(len(data["items"]), 3)

    def test_row_found_by_content_not_id(self):
        # Row id can change; the row with 'results' must be found.
        text = "ff:other stuff\nabc:{\"results\":[],\"pagination\":{\"page\":1,\"totalPages\":1,\"totalDocs\":0},\"success\":true}"
        data = hl.parse_page(text)
        self.assertEqual(data["page"], 1)

    def test_no_usable_row(self):
        with self.assertRaises(hl.HumbleFormatError):
            hl.parse_page("0:{\"a\":1}\n1:{\"b\":2}")

    def test_success_false(self):
        with self.assertRaises(hl.HumbleFormatError):
            hl.parse_page("1:{\"results\":[],\"pagination\":{\"page\":1,\"totalPages\":1,\"totalDocs\":0},\"success\":false}")

    def test_missing_pagination(self):
        with self.assertRaises(hl.HumbleFormatError):
            hl.parse_page("1:{\"results\":[],\"success\":true}")


class TestKeysFromItems(unittest.TestCase):
    def test_basic_key_fields(self):
        item = _make_item("item-1", title="Bundle Item", sub_title="My Bundle",
                          keys=[_make_key("k1", title="Cool Game", key_type="gog",
                                          key_formatted="XXXX-YYYY", redeemed_at="2026-01-01T00:00:00.000Z")])
        keys = hl.keys_from_items([item])
        self.assertEqual(len(keys), 1)
        k = keys[0]
        self.assertEqual(k["key_id"], "k1")
        self.assertEqual(k["content_id"], "item-1")
        self.assertEqual(k["human_name"], "Cool Game")
        self.assertEqual(k["bundle"], "My Bundle")
        self.assertEqual(k["key_type_human_name"], "gog")
        self.assertEqual(k["redeemed_key_val"], "XXXX-YYYY")
        self.assertTrue(k["is_revealed"])
        self.assertFalse(k["is_gift"])
        self.assertFalse(k["is_expired"])
        self.assertEqual(k["expires"], "")

    def test_redeemed_key_val_omitted_when_not_shown(self):
        item = _make_item("item-2", keys=[_make_key("k2", key_formatted=None)])
        keys = hl.keys_from_items([item])
        self.assertEqual(len(keys), 1)
        self.assertNotIn("redeemed_key_val", keys[0])

    def test_is_revealed_when_redeemed_at_set_but_key_not_shown(self):
        item = _make_item("item-3", keys=[_make_key("k3", redeemed_at="2026-01-01T00:00:00.000Z")])
        keys = hl.keys_from_items([item])
        self.assertTrue(keys[0]["is_revealed"])

    def test_is_gift(self):
        item = _make_item("item-4", keys=[_make_key("k4", gift="gifted")])
        keys = hl.keys_from_items([item])
        self.assertTrue(keys[0]["is_gift"])

    def test_is_expired_when_expired_flag(self):
        item = _make_item("item-5", keys=[_make_key("k5", expired=True)])
        keys = hl.keys_from_items([item])
        self.assertTrue(keys[0]["is_expired"])

    def test_is_expired_when_unavailable_after_passed(self):
        now = datetime(2026, 12, 26, tzinfo=timezone.utc)
        item = _make_item("item-6", keys=[_make_key("k6", unavailable_after="2020-01-01T00:00:00.000Z")])
        keys = hl.keys_from_items([item], now=now)
        self.assertTrue(keys[0]["is_expired"])

    def test_not_expired_when_revealed_even_if_expired_flag(self):
        item = _make_item("item-7", keys=[_make_key("k7", redeemed_at="2026-01-01T00:00:00.000Z", expired=True)])
        keys = hl.keys_from_items([item])
        self.assertFalse(keys[0]["is_expired"])

    def test_expires_field(self):
        item = _make_item("item-8", keys=[_make_key("k8", unavailable_after="2027-06-01T12:00:00.000Z")])
        keys = hl.keys_from_items([item])
        self.assertEqual(keys[0]["expires"], "2027-06-01T12:00:00.000Z")

    def test_undefined_treated_as_null(self):
        item = _make_item("item-9", keys=[{
            "id": "k9", "title": "T", "type": "$undefined",
            "redemptionData": {"keyFormatted": "$undefined"},
            "redeemedAt": "$undefined", "giftStatus": "unassigned",
            "expired": False, "unavailableAfter": "$undefined", "outOfStock": False,
        }])
        keys = hl.keys_from_items([item])
        self.assertEqual(keys[0]["key_type_human_name"], "unknown")
        self.assertNotIn("redeemed_key_val", keys[0])
        self.assertEqual(keys[0]["expires"], "")

    def test_item_without_entitlements_does_not_crash(self):
        items = [{"id": "item-x", "title": "No Ent", "subTitle": "", "itemType": "content-entitlement"}]
        keys = hl.keys_from_items(items)
        self.assertEqual(keys, [])

    def test_duplicate_key_ids_appear_once(self):
        keys = [_make_key("dup"), _make_key("dup")]
        item = _make_item("item-d", keys=keys)
        result = hl.keys_from_items([item])
        self.assertEqual(len(result), 1)

    def test_out_of_stock(self):
        item = _make_item("item-oos", keys=[_make_key("ko", out_of_stock=True)])
        keys = hl.keys_from_items([item])
        self.assertTrue(keys[0]["out_of_stock"])

    def test_undefined_title_gives_empty_string(self):
        item = _make_item("item-undef-title", keys=[{
            "id": "k-undef-title", "title": "$undefined", "type": "steam",
            "redemptionData": {"keyFormatted": None}, "redeemedAt": None,
            "giftStatus": "unassigned", "expired": False,
            "unavailableAfter": None, "outOfStock": False,
        }])
        keys = hl.keys_from_items([item])
        self.assertEqual(keys[0]["human_name"], "")

    def test_undefined_giftStatus_is_false(self):
        item = _make_item("item-undef-gift", keys=[{
            "id": "k-undef-gift", "title": "G", "type": "steam",
            "redemptionData": {"keyFormatted": None}, "redeemedAt": None,
            "giftStatus": "$undefined", "expired": False,
            "unavailableAfter": None, "outOfStock": False,
        }])
        keys = hl.keys_from_items([item])
        self.assertFalse(keys[0]["is_gift"])

    def test_undefined_expired_is_false(self):
        item = _make_item("item-undef-expired", keys=[{
            "id": "k-undef-expired", "title": "E", "type": "steam",
            "redemptionData": {"keyFormatted": None}, "redeemedAt": None,
            "giftStatus": "unassigned", "expired": "$undefined",
            "unavailableAfter": None, "outOfStock": False,
        }])
        keys = hl.keys_from_items([item])
        self.assertFalse(keys[0]["is_expired"])

    def test_undefined_outOfStock_is_false(self):
        item = _make_item("item-undef-oos", keys=[{
            "id": "k-undef-oos", "title": "O", "type": "steam",
            "redemptionData": {"keyFormatted": None}, "redeemedAt": None,
            "giftStatus": "unassigned", "expired": False,
            "unavailableAfter": None, "outOfStock": "$undefined",
        }])
        keys = hl.keys_from_items([item])
        self.assertFalse(keys[0]["out_of_stock"])

    def test_undefined_redemptionData_not_a_dict(self):
        item = _make_item("item-undef-redempt", keys=[{
            "id": "k-undef-redempt", "title": "R", "type": "steam",
            "redemptionData": "$undefined", "redeemedAt": None,
            "giftStatus": "unassigned", "expired": False,
            "unavailableAfter": None, "outOfStock": False,
        }])
        keys = hl.keys_from_items([item])
        self.assertNotIn("redeemed_key_val", keys[0])
        self.assertFalse(keys[0]["is_revealed"])

    def test_undefined_item_id_gives_empty_content_id(self):
        item = {"id": "$undefined", "title": "I", "subTitle": "B",
                "itemType": "content-entitlement",
                "entitlements": {"keys": [{
                    "id": "k-undef-item-id", "title": "T", "type": "steam",
                    "redemptionData": {"keyFormatted": None}, "redeemedAt": None,
                    "giftStatus": "unassigned", "expired": False,
                    "unavailableAfter": None, "outOfStock": False,
                }], "downloads": []}}
        keys = hl.keys_from_items([item])
        self.assertEqual(keys[0]["content_id"], "")

    def test_undefined_item_subTitle_gives_empty_bundle(self):
        item = _make_item("item-undef-sub", sub_title="$undefined",
                          keys=[_make_key("k-undef-sub")])
        keys = hl.keys_from_items([item])
        self.assertEqual(keys[0]["bundle"], "")

    def test_undefined_item_entitlements_skips_item(self):
        item = {"id": "item-undef-ent", "title": "T", "subTitle": "B",
                "itemType": "content-entitlement", "entitlements": "$undefined"}
        keys = hl.keys_from_items([item])
        self.assertEqual(keys, [])


class TestGroupTitles(unittest.TestCase):
    def test_fixture_group_titles(self):
        data = hl.parse_page(_fixture("library-page-1.txt"))
        titles = hl.group_titles(data["items"])
        self.assertEqual(titles, ["January 2022 Example Choice"])

    def test_no_groups(self):
        items = [_make_item("a"), _make_item("b")]
        self.assertEqual(hl.group_titles(items), [])

    def test_undefined_itemType_not_group(self):
        items = [_make_item("a", item_type="$undefined", title="A")]
        self.assertEqual(hl.group_titles(items), [])

    def test_undefined_title_skipped(self):
        items = [{"id": "g1", "title": "$undefined", "subTitle": "",
                  "itemType": "entitlement-group",
                  "entitlements": {"keys": [], "downloads": []}}]
        self.assertEqual(hl.group_titles(items), [])


class TestFindActionId(unittest.TestCase):
    def test_find_exact_name(self):
        js = '...(0,r.createServerReference)("0123456789abcdef0123456789abcdef01234567",r.callServer,void 0,r.findSourceMapURL,"filterUserLibrary")...'
        self.assertEqual(hl.find_action_id(js, "filterUserLibrary"), "0123456789abcdef0123456789abcdef01234567")

    def test_not_confused_with_prefix(self):
        js = '...(0,r.createServerReference)("0123456789abcdef0123456789abcdef01234568",r.callServer,void 0,r.findSourceMapURL,"filterUserLibraryOld")...'
        self.assertIsNone(hl.find_action_id(js, "filterUserLibrary"))

    def test_multiple_actions_in_one_file(self):
        js = '''
        (0,r.createServerReference)("0123456789abcdef0123456789abcdef01234569",r.callServer,void 0,r.findSourceMapURL,"filterUserLibrary")
        (0,r.createServerReference)("0123456789abcdef0123456789abcdef0123456a",r.callServer,void 0,r.findSourceMapURL,"getSomethingElse")
        '''
        self.assertEqual(hl.find_action_id(js, "filterUserLibrary"), "0123456789abcdef0123456789abcdef01234569")
        self.assertEqual(hl.find_action_id(js, "getSomethingElse"), "0123456789abcdef0123456789abcdef0123456a")

    def test_not_found(self):
        self.assertIsNone(hl.find_action_id("no actions here", "filterUserLibrary"))


class TestFetchLibrary(unittest.TestCase):
    def test_two_pages(self):
        pages = {
            1: _make_page([_make_item("i1", keys=[_make_key("k1")])], page=1, total_pages=2, total_docs=2),
            2: _make_page([_make_item("i2", keys=[_make_key("k2")])], page=2, total_pages=2, total_docs=2),
        }
        calls = []
        def post(fields, action_id):
            calls.append((fields, action_id))
            page = int(fields[4][1])  # _1_page
            return 200, pages[page]
        items = hl.fetch_library(post, "a" * 40)
        self.assertEqual(len(items), 2)
        self.assertEqual(len(calls), 2)
        # Verify field order for first call
        names = [f[0] for f in calls[0][0]]
        self.assertEqual(names, [
            "_1_requestId", "_1_query", "_1_sort", "_1_cursor", "_1_page",
            "_1_limit", "_1_hideRevealed", "_1_hideExpired", "_1_dateExpires", "0"
        ])

    def test_status_409_raises_stale(self):
        def post(fields, action_id):
            return 409, ""
        with self.assertRaises(hl.StaleActionError):
            hl.fetch_library(post, "b" * 40)

    def test_other_status_raises_format_error(self):
        def post(fields, action_id):
            return 500, "server error"
        with self.assertRaises(hl.HumbleFormatError):
            hl.fetch_library(post, "c" * 40)

    def test_item_count_mismatch_raises(self):
        def post(fields, action_id):
            return 200, _make_page([_make_item("i1")], total_docs=5)
        with self.assertRaises(hl.HumbleFormatError):
            hl.fetch_library(post, "d" * 40)

    def test_rejects_wrong_page_changed_totals_and_duplicate_items(self):
        first = _make_page([_make_item("i1")], page=1, total_pages=2, total_docs=2)
        cases = (
            ("different page", first),
            ("pagination changed", _make_page([_make_item("i2")], page=2, total_pages=3, total_docs=2)),
            ("pagination changed", _make_page([_make_item("i2")], page=2, total_pages=2, total_docs=3)),
            ("duplicate item", _make_page([_make_item("i1")], page=2, total_pages=2, total_docs=2)),
            ("missing its id", _make_page([_make_item("$undefined")], page=2, total_pages=2, total_docs=2)),
        )
        for message, second in cases:
            with self.subTest(message=message):
                pages = iter((first, second))
                with self.assertRaisesRegex(hl.HumbleFormatError, message):
                    hl.fetch_library(lambda fields, action_id: (200, next(pages)), "a" * 40)


class TestWriteCsv(unittest.TestCase):
    def test_basic_csv(self):
        keys = [
            {"human_name": "Game, A", "redeemed_key_val": "KEY1", "is_gift": False,
             "key_type_human_name": "steam", "is_expired": False, "steam_ownership": "",
             "expires": "", "bundle": "Bundle \"B\""},
        ]
        with tempfile.NamedTemporaryFile(mode="w", delete=False, suffix=".csv") as f:
            path = f.name
        try:
            hl.write_csv(keys, path)
            with open(path, encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f)
                rows = list(reader)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["human_name"], "Game, A")
            self.assertEqual(rows[0]["bundle"], "Bundle \"B\"")
        finally:
            os.unlink(path)

    def test_missing_fields_stay_empty(self):
        keys = [{"human_name": "Only Name"}]
        with tempfile.NamedTemporaryFile(mode="w", delete=False, suffix=".csv") as f:
            path = f.name
        try:
            hl.write_csv(keys, path)
            with open(path, encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f)
                rows = list(reader)
            self.assertEqual(rows[0]["human_name"], "Only Name")
            self.assertEqual(rows[0]["redeemed_key_val"], "")
        finally:
            os.unlink(path)


if __name__ == "__main__":
    unittest.main()
