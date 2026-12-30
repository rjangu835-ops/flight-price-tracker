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


    def test_validate_serpapi_key(self):
        # Empty / unset -> disabled cleanly
        self.assertEqual(tracker.validate_serpapi_key(None), (None, None))
        self.assertEqual(tracker.validate_serpapi_key("   \n\t "), (None, None))
        # Valid key with surrounding whitespace -> stripped
        valid_key = "a1b2c3d4e5f6g7h8i9j0k1l2"
        self.assertEqual(tracker.validate_serpapi_key(f"  {valid_key}\n"), (valid_key, None))
        # Quoted key -> non-secret error
        bad_secret = '"super_secret_quoted_key_123456"'
        key, err = tracker.validate_serpapi_key(bad_secret)
        self.assertIsNone(key)
        self.assertIn("quotes", err)
        self.assertNotIn("super_secret_quoted_key_123456", err)
        # Placeholder -> non-secret error
        key, err = tracker.validate_serpapi_key("your_api_key_here_12345")
        self.assertIsNone(key)
        self.assertIn("placeholder", err)
        # Internal whitespace -> non-secret error
        key, err = tracker.validate_serpapi_key("abcd1234 efgh5678 ijkl9012")
        self.assertIsNone(key)
        self.assertIn("whitespace", err)
        # Too short -> non-secret error
        key, err = tracker.validate_serpapi_key("shortkey")
        self.assertIsNone(key)
        self.assertIn("too short", err)

    def test_serpapi_401_and_403_raise_auth_error_without_secret(self):
        secret = "abc123def456ghi789jkl012"
        config = tracker.load_config(tracker.DEFAULT_CONFIG_PATH)
        for status, reason in ((401, "Unauthorized"), (403, "Forbidden")):
            mock_resp = MagicMock()
            mock_resp.status_code = status
            mock_resp.reason_phrase = reason
            with patch("tracker.httpx.get", return_value=mock_resp):
                with self.assertRaises(tracker.SerpApiAuthError) as ctx:
                    tracker.fetch_with_serpapi("IMF", "DEL", "2027-01-20", config, secret)
                self.assertIn(str(status), str(ctx.exception))
                self.assertNotIn(secret, str(ctx.exception))

    def test_run_tracker_fails_fast_on_serpapi_401(self):
        secret = "abc123def456ghi789jkl012"
        mock_resp = MagicMock()
        mock_resp.status_code = 401
        mock_resp.reason_phrase = "Unauthorized"
        with tempfile.TemporaryDirectory() as tmp:
            data_path = Path(tmp) / "prices.json"
            with (
                patch.dict("os.environ", {"SERPAPI_API_KEY": f"  {secret}  "}, clear=False),
                patch("tracker.httpx.get", return_value=mock_resp) as mock_get,
                patch("tracker.fetch_with_fli") as mock_fli,
                patch("tracker.fetch_with_fast_flights") as mock_ff,
            ):
                rc = tracker.run_tracker(data_path=data_path, send_alerts=False)
                self.assertEqual(rc, 1)
                self.assertEqual(mock_get.call_count, 1)
                mock_fli.assert_not_called()
                mock_ff.assert_not_called()
                self.assertFalse(data_path.exists())

    def test_run_tracker_fails_fast_on_invalid_serpapi_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_path = Path(tmp) / "prices.json"
            with (
                patch.dict("os.environ", {"SERPAPI_API_KEY": "bad"}, clear=False),
                patch("tracker.httpx.get") as mock_get,
                patch("tracker.fetch_with_fli") as mock_fli,
            ):
                rc = tracker.run_tracker(data_path=data_path, send_alerts=False)
                self.assertEqual(rc, 1)
                mock_get.assert_not_called()
                mock_fli.assert_not_called()

    def test_fli_parser_guards_against_index_and_attribute_errors(self):
        config = tracker.load_config(tracker.DEFAULT_CONFIG_PATH)

        class BadFlight:
            price = "not-a-number"

        class PartialFlight:
            price = 8420
            legs = [object()]  # missing airline/flight_number/datetime attributes
            stops = "weird"
            duration = None

        fake_search = MagicMock()
        fake_search.return_value.search.return_value = [(), BadFlight(), PartialFlight()]
        with patch("fli.search.SearchFlights", fake_search):
            res = tracker.fetch_with_fli("IMF", "DEL", "2027-01-20", config)
            self.assertIsNotNone(res)
            self.assertEqual(res.price_inr, 8420)
            self.assertEqual(res.provider, "fli")

        # Unexpected exception inside SearchFlights().search -> ProviderParseError (never raw IndexError)
        fake_search.return_value.search.side_effect = IndexError("list index out of range")
        with patch("fli.search.SearchFlights", fake_search):
            with self.assertRaises(tracker.ProviderParseError):
                tracker.fetch_with_fli("IMF", "DEL", "2027-01-20", config)

    def test_fast_flights_parser_guards_against_shape_changes(self):
        config = tracker.load_config(tracker.DEFAULT_CONFIG_PATH)

        class WeirdObj:
            price = "₹8,650"
            airlines = ["IndiGo"]
            stops = "1 stop"
            duration = 320
            departure = "09:10"
            arrival = "14:30"

        class ContainerResult:
            flights = [object(), WeirdObj()]

        with patch("fast_flights.get_flights", return_value=ContainerResult()):
            res = tracker.fetch_with_fast_flights("IMF", "DEL", "2027-01-20", config)
            self.assertIsNotNone(res)
            self.assertEqual(res.price_inr, 8650)
            self.assertEqual(res.stops, 1)
            self.assertEqual(res.provider, "fast-flights")

        with patch("fast_flights.get_flights", side_effect=AttributeError("missing attr")):
            with self.assertRaises(tracker.ProviderParseError):
                tracker.fetch_with_fast_flights("IMF", "DEL", "2027-01-20", config)

    def test_fetch_lowest_fare_falls_back_from_fli_to_fast_flights(self):
        config = tracker.load_config(tracker.DEFAULT_CONFIG_PATH)
        fallback_fare = tracker.FareResult(
            price_inr=8700,
            travel_date="2027-01-20",
            airline="Air India Express",
            flight_number="",
            stops=1,
            duration_minutes=340,
            departure_time="21:05",
            arrival_time="02:45",
            booking_url="https://www.google.com/travel/flights?q=test",
            provider="fast-flights",
        )
        with (
            patch.dict("os.environ", {"SERPAPI_API_KEY": ""}, clear=False),
            patch("tracker.fetch_with_fli", side_effect=tracker.ProviderParseError("shape changed")),
            patch("tracker.fetch_with_fast_flights", return_value=fallback_fare),
        ):
            res = tracker.fetch_lowest_fare("IMF", "DEL", "2027-01-20", config)
            self.assertEqual(res.provider, "fast-flights")
            self.assertEqual(res.price_inr, 8700)

    def test_mock_fares_mode_runs_without_external_apis_and_alerts(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_path = Path(tmp) / "prices.json"
            with (
                patch.dict("os.environ", {"MOCK_FARES": "1", "SERPAPI_API_KEY": "invalid"}, clear=False),
                patch("tracker.fetch_lowest_fare") as mock_fetch,
                patch("tracker.send_telegram_message", return_value=True) as mock_tg,
            ):
                rc = tracker.main(["--data", str(data_path)])
                self.assertEqual(rc, 0)
                mock_fetch.assert_not_called()
                # IMF-DEL and IMF-JAI are priced below target in mock mode
                self.assertEqual(mock_tg.call_count, 2)
                self.assertIn("[MOCK TEST]", mock_tg.call_args_list[0].args[0])
                saved = json.loads(data_path.read_text(encoding="utf-8"))
                self.assertEqual(saved["metadata"]["source"], "sample")
                self.assertEqual(set(saved["routes"].keys()), {"IMF-DEL", "DEL-IMF", "IMF-JAI", "JAI-IMF"})
                self.assertEqual(saved["routes"]["IMF-DEL"]["history"][0]["source"], "mock")


if __name__ == "__main__":
    unittest.main()
