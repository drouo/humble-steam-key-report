import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from report_mode import (
    LIBRARY_URL, HumbleFormatError, read_library, report_rows, reveal_for_action, write_reports,
)

FIXTURES = Path(__file__).parent / "fixtures"


class ReportModeTests(unittest.TestCase):
    def test_reveal_click_captures_only_the_requested_key(self):
        key = {"id": "wanted", "type": "steam", "title": "Game"}
        before = [{"id": "item", "entitlements": {"keys": [key]}}]
        after = [{"id": "item", "entitlements": {"keys": [
            dict(key, redemptionData={"keyFormatted": "ABCDE-ABCDE-ABCDE"}),
        ]}}]
        driver = Mock()
        driver.get.side_effect = lambda url: setattr(driver, "current_url", url)
        button = Mock(text="Reveal Key")
        driver.find_elements.return_value = [button]
        with patch("report_mode.read_library", side_effect=[before, after]):
            captured = reveal_for_action(driver, "wanted")
        button.click.assert_called_once()
        self.assertEqual(captured["redeemed_key_val"], "ABCDE-ABCDE-ABCDE")

        with patch("report_mode.read_library", return_value=after):
            with self.assertRaisesRegex(HumbleFormatError, "no longer eligible"):
                reveal_for_action(driver, "wanted")
        button.click.assert_called_once()

    def test_library_retries_stale_action_and_reads_both_pages(self):
        driver = Mock(current_url=LIBRARY_URL)
        driver.execute_script.return_value = [LIBRARY_URL + "/chunk"]
        action = 'createServerReference("a123",callServer,"filterUserLibrary")'
        driver.execute_async_script.side_effect = [
            (200, action), (409, ""),
            (200, action),
            (200, (FIXTURES / "library-page-1.txt").read_text(encoding="utf-8")),
            (200, (FIXTURES / "library-page-2.txt").read_text(encoding="utf-8")),
        ]
        items = read_library(driver)
        driver.refresh.assert_called_once()
        self.assertGreater(len(items), 1)
        posted = driver.execute_async_script.call_args.args[2]
        self.assertIn(("_1_page", "2"), posted)

    def test_exports_only_steam_keys_with_safe_actions_and_duplicate_titles(self):
        items = [{"id": "bundle", "entitlements": {"keys": [
            {"id": "1", "title": "<script>Game</script>", "type": "steam",
             "redemptionData": {"keyFormatted": "ABCDE-ABCDE-ABCDE"},
             "unavailableAfter": "2027-01-05T18:00:00Z"},
            {"id": "2", "title": "<script>Game</script>", "type": "steam",
             "redeemedAt": "2026-12-01T00:00:00Z"},
            {"id": "3", "title": "=Unsafe", "type": "steam", "redeemable": False},
            {"id": "4", "title": "Other Store", "type": "gog"},
            {"id": "5", "title": "Gift", "type": "steam", "giftStatus": "gifted",
             "redemptionData": {"keyFormatted": "ZZZZZ-ZZZZZ-ZZZZZ"}},
            {"id": "6", "title": "Unrevealed game", "type": "steam"},
        ]}}]
        lookup = Mock(return_value={"genres": ["Adventure"], "modes": ["Single-player", "Online Co-op"],
                                    "rating": "90% positive (100 reviews)", "price": "$9.99"})
        rows = report_rows(items, lookup)
        self.assertEqual([row["status"] for row in rows],
                         ["Code captured", "Revealed, code missing", "Unavailable", "Gifted", "Unrevealed"])
        lookup.assert_any_call("<script>Game</script>")
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            html = write_reports(
                rows, [], output, "http://127.0.0.1:12345/token", steam_handoffs={"1"},
            ).read_text(encoding="utf-8")
            self.assertEqual(html.count(">Redeem now<"), 1)
            self.assertIn("<strong>Redeemed!</strong><small>Finish activation in Steam.</small>", html)
            self.assertEqual(html.count("Send to friend"), 1)
            self.assertEqual(html.count('name="key_id" value="6"'), 2)
            self.assertNotIn('name="key_id" value="1"', html)
            self.assertIn("90% positive (100 reviews)", html)
            self.assertIn('data-code="ABCDE-ABCDE-ABCDE"', html)
            self.assertIn("Online Co-op", html)
            self.assertIn('data-players="single multi"', html)
            self.assertIn('<option>Adventure</option>', html)
            self.assertIn("2027-01-05T18:00:00Z", html)
            self.assertIn("&lt;script&gt;Game&lt;/script&gt;", html)
            self.assertNotIn("ZZZZZ-ZZZZZ-ZZZZZ", html)
            with (output / "library.csv").open(encoding="utf-8-sig", newline="") as handle:
                exported = list(csv.DictReader(handle))
            self.assertEqual(exported[2]["title"], "'=Unsafe")
            self.assertEqual(exported[0]["expires"], "2027-01-05T18:00:00Z")
            self.assertEqual(exported[0]["price"], "$9.99")
