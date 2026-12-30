"""Offline unit tests for tracker.py."""

import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import tracker


class TestFlightPriceTracker(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 30, 9, 0, 0, tzinfo=tracker.IST)
        self.sample_fare = tracker.FareResult(
            price_inr=8150,
            travel_date="2027-01-20",
            airline="IndiGo",
            flight_number="6E 2317",
            stops=0,
            duration_minutes=190,
            departure_time="14:20",
            arrival_time="17:30",
            booking_url="https://www.google.com/travel/flights?q=test",
            provider="fli",
        )

    def test_format_inr_indian_grouping(self):
        self.assertEqual(tracker.format_inr(850), "₹850")
        self.assertEqual(tracker.format_inr(8500), "₹8,500")
        self.assertEqual(tracker.format_inr(123456), "₹1,23,456")

    def test_should_send_alert_strict_below_target(self):
        self.assertTrue(tracker.should_send_alert(8499, 8500, [], self.now))
        self.assertFalse(tracker.should_send_alert(8500, 8500, [], self.now))
        self.assertTrue(tracker.should_send_alert(8500, 8500, [], self.now, alert_when_equal=True))
        self.assertFalse(tracker.should_send_alert(9000, 8500, [], self.now))

    def test_should_send_alert_respects_cooldown_unless_cheaper(self):
        recent_alert = {
            "date": "2026-12-30",
            "timestamp": (self.now - timedelta(hours=3)).isoformat(),
            "price_inr": 8200,
            "alert_sent": True,
        }
        # Same price within cooldown -> suppress
        self.assertFalse(tracker.should_send_alert(8200, 8500, [recent_alert], self.now, cooldown_hours=12))
        # Higher price within cooldown -> suppress
        self.assertFalse(tracker.should_send_alert(8350, 8500, [recent_alert], self.now, cooldown_hours=12))
        # Strictly cheaper price within cooldown -> alert again!
        self.assertTrue(tracker.should_send_alert(7990, 8500, [recent_alert], self.now, cooldown_hours=12))
        # Old alert outside cooldown -> alert again
        old_alert = {**recent_alert, "timestamp": (self.now - timedelta(hours=24)).isoformat()}
        self.assertTrue(tracker.should_send_alert(8200, 8500, [old_alert], self.now, cooldown_hours=12))

    def test_format_telegram_message_contains_details(self):
        msg = tracker.format_telegram_message("IMF", "DEL", "Imphal", "New Delhi", self.sample_fare, 8500)
        self.assertIn("IMF → DEL", msg)
        self.assertIn("₹8,150", msg)
        self.assertIn("₹8,500", msg)
        self.assertIn("save ₹350", msg)
        self.assertIn("IndiGo (6E 2317)", msg)
        self.assertIn("Non-stop", msg)

    def test_send_telegram_message_skips_when_env_missing(self):
        with patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "", "TELEGRAM_CHAT_ID": ""}, clear=False):
            self.assertFalse(tracker.send_telegram_message("hello"))

    def test_send_telegram_message_posts_payload(self):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"ok": True}
        mock_resp.raise_for_status.return_value = None
        with patch("tracker.httpx.post", return_value=mock_resp) as mock_post:
            ok = tracker.send_telegram_message("Drop alert", bot_token="tok123", chat_id="999")
            self.assertTrue(ok)
            mock_post.assert_called_once()
            args, kwargs = mock_post.call_args
            self.assertIn("bot" + "tok123", args[0])
            self.assertEqual(kwargs["json"]["chat_id"], "999")
            self.assertEqual(kwargs["json"]["parse_mode"], "HTML")

    def test_record_daily_entry_keeps_lowest_live_price(self):
        data = {"metadata": {"currency": "INR", "source": "live"}, "routes": {}}
        route = {"id": "IMF-DEL", "origin": "IMF", "destination": "DEL", "origin_city": "Imphal", "destination_city": "New Delhi"}
        e1 = {"date": "2026-12-30", "price_inr": 8400, "source": "live", "alert_sent": True}
        e2 = {"date": "2026-12-30", "price_inr": 8900, "source": "live", "alert_sent": False}
        e3 = {"date": "2026-12-30", "price_inr": 8100, "source": "live", "alert_sent": False}

        tracker.record_daily_entry(data, route, e1)
        tracker.record_daily_entry(data, route, e2)
        self.assertEqual(data["routes"]["IMF-DEL"]["history"][0]["price_inr"], 8400)
        tracker.record_daily_entry(data, route, e3)
        self.assertEqual(data["routes"]["IMF-DEL"]["history"][0]["price_inr"], 8100)

    def test_demo_seed_and_atomic_save(self):
        config = tracker.load_config(tracker.DEFAULT_CONFIG_PATH)
        demo = tracker.generate_demo_data(config, days=10)
        self.assertEqual(demo["metadata"]["source"], "sample")
        self.assertEqual(set(demo["routes"].keys()), {"IMF-DEL", "DEL-IMF", "IMF-JAI", "JAI-IMF"})
        for route_id, bucket in demo["routes"].items():
            self.assertEqual(len(bucket["history"]), 10, f"Expected 10 entries for {route_id}")

        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "data" / "prices.json"
            tracker.save_price_data(demo, out_path)
            loaded = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(loaded["metadata"]["currency"], "INR")
            self.assertEqual(len(loaded["routes"]["IMF-DEL"]["history"]), 10)


if __name__ == "__main__":
    unittest.main()
