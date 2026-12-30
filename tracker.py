#!/usr/bin/env python3
"""Daily lowest flight price tracker (INR) with Telegram price-drop alerts.

Tracks configured routes (default: IMF-DEL, DEL-IMF, IMF-JAI, JAI-IMF),
persists historical daily lows to data/prices.json, and sends Telegram alerts
whenever a fare drops below the route's target price in config.json.

Providers (tried in order):
  1. SerpApi Google Flights API  — automatically used if SERPAPI_API_KEY is set
  2. fli (`flights`)             — free zero-key Google Flights client
  3. fast-flights                — free zero-key fallback scraper

Use `--seed-demo` to generate realistic clearly-labeled sample data for previewing
the dashboard before the first live run.
"""

from __future__ import annotations

import argparse
import html
import json
import logging
import os
import random
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import httpx

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

ROOT_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = ROOT_DIR / "config.json"
DEFAULT_DATA_PATH = ROOT_DIR / "data" / "prices.json"
IST = ZoneInfo("Asia/Kolkata")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("flight-price-tracker")


@dataclass
class FareResult:
    """Normalized lowest-fare result returned by any flight data provider."""

    price_inr: int
    travel_date: str
    airline: str
    flight_number: str
    stops: int | None
    duration_minutes: int | None
    departure_time: str | None
    arrival_time: str | None
    booking_url: str
    provider: str


def format_inr(amount: int | float) -> str:
    """Format a number using Indian digit grouping with the rupee symbol."""
    value = int(round(amount))
    sign = "-" if value < 0 else ""
    digits = str(abs(value))
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        digits = ",".join(groups) + "," + tail
    return f"{sign}₹{digits}"


def build_google_flights_url(origin: str, destination: str, travel_date: str, currency: str = "INR") -> str:
    """Construct a direct Google Flights search URL for a one-way itinerary."""
    query = f"One way flights from {origin} to {destination} on {travel_date}"
    params = {"q": query, "curr": currency, "gl": "IN", "hl": "en"}
    return f"https://www.google.com/travel/flights?{urlencode(params)}"


def load_config(path: Path = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    """Load tracker configuration from config.json."""
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def load_price_data(path: Path = DEFAULT_DATA_PATH, config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Load existing historical price data, or initialize an empty structure."""
    if path.exists():
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        if "metadata" in data and "routes" in data:
            return data

    tz_name = (config or {}).get("timezone", "Asia/Kolkata")
    currency = (config or {}).get("currency", "INR")
    return {
        "metadata": {
            "currency": currency,
            "timezone": tz_name,
            "last_updated": None,
            "source": "live",
        },
        "routes": {},
    }


def save_price_data(data: dict[str, Any], path: Path = DEFAULT_DATA_PATH) -> None:
    """Atomically write price history JSON to disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".prices_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def get_travel_dates(route: dict[str, Any], config: dict[str, Any], today_ist: datetime) -> list[str]:
    """Determine which departure dates to query for a route."""
    fixed_date = route.get("travel_date")
    if fixed_date:
        return [str(fixed_date)]

    days_ahead = route.get("days_ahead", config.get("default_days_ahead", [21]))
    if isinstance(days_ahead, int):
        days_ahead = [days_ahead]
    return [(today_ist + timedelta(days=int(d))).strftime("%Y-%m-%d") for d in days_ahead]


# ---------------------------------------------------------------------------
# Flight Price Providers
# ---------------------------------------------------------------------------


def fetch_with_serpapi(
    origin: str,
    destination: str,
    travel_date: str,
    config: dict[str, Any],
    api_key: str,
) -> FareResult | None:
    """Fetch the lowest one-way fare using SerpApi's Google Flights engine."""
    params = {
        "engine": "google_flights",
        "departure_id": origin,
        "arrival_id": destination,
        "outbound_date": travel_date,
        "type": "2",  # one-way
        "currency": config.get("currency", "INR"),
        "gl": config.get("country", "IN").lower(),
        "hl": "en",
        "adults": str(config.get("passengers", 1)),
        "travel_class": {"ECONOMY": "1", "PREMIUM_ECONOMY": "2", "BUSINESS": "3", "FIRST": "4"}.get(
            config.get("seat_class", "ECONOMY").upper(), "1"
        ),
        "sort_by": "2",  # price
        "api_key": api_key,
    }
    resp = httpx.get("https://serpapi.com/search.json", params=params, timeout=25)
    resp.raise_for_status()
    payload = resp.json()
    if payload.get("error"):
        raise RuntimeError(f"SerpApi error: {payload['error']}")

    candidates = (payload.get("best_flights") or []) + (payload.get("other_flights") or [])
    priced = [c for c in candidates if isinstance(c.get("price"), (int, float))]
    if not priced:
        return None

    cheapest = min(priced, key=lambda c: c["price"])
    legs = cheapest.get("flights") or []
    first_leg = legs[0] if legs else {}
    last_leg = legs[-1] if legs else {}

    dep_time = (first_leg.get("departure_airport") or {}).get("time")
    arr_time = (last_leg.get("arrival_airport") or {}).get("time")
    if dep_time and " " in dep_time:
        dep_time = dep_time.split(" ")[-1]
    if arr_time and " " in arr_time:
        arr_time = arr_time.split(" ")[-1]

    airlines = list(dict.fromkeys(leg.get("airline", "") for leg in legs if leg.get("airline")))
    flight_nums = [leg.get("flight_number", "") for leg in legs if leg.get("flight_number")]
    stops = max(0, len(legs) - 1) if legs else None

    metadata_url = (payload.get("search_metadata") or {}).get("google_flights_url")
    return FareResult(
        price_inr=int(round(cheapest["price"])),
        travel_date=travel_date,
        airline=", ".join(airlines) or "Unknown Airline",
        flight_number=flight_nums[0] if flight_nums else "",
        stops=stops,
        duration_minutes=cheapest.get("total_duration"),
        departure_time=dep_time,
        arrival_time=arr_time,
        booking_url=metadata_url or build_google_flights_url(origin, destination, travel_date, config.get("currency", "INR")),
        provider="serpapi",
    )


def fetch_with_fli(
    origin: str,
    destination: str,
    travel_date: str,
    config: dict[str, Any],
) -> FareResult | None:
    """Fetch the lowest one-way fare using the `flights` (Fli) Google Flights library."""
    from fli.models import (
        Airport,
        FlightSearchFilters,
        FlightSegment,
        MaxStops,
        PassengerInfo,
        SeatType,
        SortBy,
    )
    from fli.search import SearchFlights

    dep_airport = getattr(Airport, origin.upper())
    arr_airport = getattr(Airport, destination.upper())
    seat_type = getattr(SeatType, config.get("seat_class", "ECONOMY").upper(), SeatType.ECONOMY)
    max_stops = getattr(MaxStops, config.get("max_stops", "ANY").upper(), MaxStops.ANY)

    filters = FlightSearchFilters(
        passenger_info=PassengerInfo(adults=int(config.get("passengers", 1))),
        flight_segments=[
            FlightSegment(
                departure_airport=[[dep_airport, 0]],
                arrival_airport=[[arr_airport, 0]],
                travel_date=travel_date,
            )
        ],
        seat_type=seat_type,
        stops=max_stops,
        sort_by=SortBy.CHEAPEST,
    )

    results = SearchFlights().search(
        filters,
        currency=config.get("currency", "INR"),
        language=config.get("language", "en-IN"),
        country=config.get("country", "IN"),
    )
    if not results:
        return None

    normalized: list[FareResult] = []
    for item in results:
        flight = item[0] if isinstance(item, tuple) else item
        price = getattr(flight, "price", None)
        if price is None:
            continue
        legs = getattr(flight, "legs", []) or []
        first_leg = legs[0] if legs else None
        last_leg = legs[-1] if legs else None

        airline_names = []
        for leg in legs:
            airline = getattr(leg, "airline", None)
            name = getattr(airline, "name", None) or getattr(airline, "value", None) or str(airline or "")
            pretty = name.replace("_", " ").title() if name.isupper() else name
            if pretty and pretty not in airline_names:
                airline_names.append(pretty)

        flight_num = getattr(first_leg, "flight_number", "") if first_leg else ""
        dep_dt = getattr(first_leg, "departure_datetime", None) if first_leg else None
        arr_dt = getattr(last_leg, "arrival_datetime", None) if last_leg else None

        normalized.append(
            FareResult(
                price_inr=int(round(price)),
                travel_date=travel_date,
                airline=", ".join(airline_names) or "Unknown Airline",
                flight_number=str(flight_num or ""),
                stops=getattr(flight, "stops", None),
                duration_minutes=getattr(flight, "duration", None),
                departure_time=dep_dt.strftime("%H:%M") if hasattr(dep_dt, "strftime") else None,
                arrival_time=arr_dt.strftime("%H:%M") if hasattr(arr_dt, "strftime") else None,
                booking_url=build_google_flights_url(origin, destination, travel_date, config.get("currency", "INR")),
                provider="fli",
            )
        )

    return min(normalized, key=lambda r: r.price_inr) if normalized else None


def fetch_with_fast_flights(
    origin: str,
    destination: str,
    travel_date: str,
    config: dict[str, Any],
) -> FareResult | None:
    """Fallback fetcher using the `fast-flights` library."""
    from fast_flights import FlightQuery, Passengers, create_query, get_flights

    seat_map = {
        "ECONOMY": "economy",
        "PREMIUM_ECONOMY": "premium-economy",
        "BUSINESS": "business",
        "FIRST": "first",
    }
    query = create_query(
        flights=[FlightQuery(date=travel_date, from_airport=origin.upper(), to_airport=destination.upper())],
        seat=seat_map.get(config.get("seat_class", "ECONOMY").upper(), "economy"),
        trip="one-way",
        passengers=Passengers(adults=int(config.get("passengers", 1))),
        currency=config.get("currency", "INR"),
        language=config.get("language", "en-IN"),
    )
    results = get_flights(query)
    if not results:
        return None

    candidates = []
    for flight in results:
        raw_price = getattr(flight, "price", None)
        if raw_price is None:
            continue
        if isinstance(raw_price, str):
            digits = "".join(ch for ch in raw_price if ch.isdigit())
            if not digits:
                continue
            price_val = int(digits)
        else:
            price_val = int(round(raw_price))

        airlines = getattr(flight, "airlines", None) or [getattr(flight, "name", "Unknown Airline")]
        stops = getattr(flight, "stops", None)
        if isinstance(stops, str):
            stops = 0 if "non" in stops.lower() else int("".join(filter(str.isdigit, stops)) or 0)

        candidates.append(
            FareResult(
                price_inr=price_val,
                travel_date=travel_date,
                airline=", ".join(str(a) for a in airlines if a) or "Unknown Airline",
                flight_number="",
                stops=stops if isinstance(stops, int) else None,
                duration_minutes=getattr(flight, "duration", None)
                if isinstance(getattr(flight, "duration", None), int)
                else None,
                departure_time=getattr(flight, "departure", None),
                arrival_time=getattr(flight, "arrival", None),
                booking_url=build_google_flights_url(origin, destination, travel_date, config.get("currency", "INR")),
                provider="fast-flights",
            )
        )

    return min(candidates, key=lambda r: r.price_inr) if candidates else None


def fetch_lowest_fare(
    origin: str,
    destination: str,
    travel_date: str,
    config: dict[str, Any],
) -> FareResult:
    """Query configured providers in priority order and return the lowest fare."""
    errors: list[str] = []

    serpapi_key = os.environ.get("SERPAPI_API_KEY", "").strip()
    if serpapi_key:
        try:
            result = fetch_with_serpapi(origin, destination, travel_date, config, serpapi_key)
            if result:
                return result
            errors.append("serpapi: no flights returned")
        except Exception as exc:
            errors.append(f"serpapi: {type(exc).__name__}: {exc}")

    for name, fn in (("fli", fetch_with_fli), ("fast-flights", fetch_with_fast_flights)):
        try:
            result = fn(origin, destination, travel_date, config)
            if result:
                return result
            errors.append(f"{name}: no flights returned")
        except Exception as exc:
            errors.append(f"{name}: {type(exc).__name__}: {exc}")

    raise RuntimeError(f"All providers failed for {origin}->{destination} on {travel_date}: " + " | ".join(errors))


# ---------------------------------------------------------------------------
# Telegram Alerts
# ---------------------------------------------------------------------------


def should_send_alert(
    price_inr: int,
    target_price_inr: int,
    route_history: list[dict[str, Any]],
    now_ist: datetime,
    cooldown_hours: float = 12,
    alert_when_equal: bool = False,
) -> bool:
    """Check whether a price qualifies for a Telegram alert without spamming."""
    meets_target = price_inr <= target_price_inr if alert_when_equal else price_inr < target_price_inr
    if not meets_target:
        return False

    if cooldown_hours <= 0:
        return True

    cutoff = now_ist - timedelta(hours=cooldown_hours)
    for entry in reversed(route_history):
        if not entry.get("alert_sent"):
            continue
        ts = entry.get("timestamp")
        if not ts:
            continue
        try:
            sent_at = datetime.fromisoformat(ts)
            if sent_at.tzinfo is None:
                sent_at = sent_at.replace(tzinfo=IST)
            if sent_at >= cutoff:
                # Only re-alert within cooldown if price dropped strictly lower than last alerted fare
                prev_price = entry.get("price_inr")
                return prev_price is not None and price_inr < prev_price
        except ValueError:
            continue

    return True


def format_telegram_message(
    origin: str,
    destination: str,
    origin_city: str,
    destination_city: str,
    fare: FareResult,
    target_price_inr: int,
) -> str:
    """Build a crisp HTML-formatted Telegram price-drop alert."""
    savings = max(0, target_price_inr - fare.price_inr)
    stops_label = "Non-stop" if fare.stops == 0 else (f"{fare.stops} stop{'s' if fare.stops != 1 else ''}" if fare.stops is not None else "—")
    duration_label = f"{fare.duration_minutes // 60}h {fare.duration_minutes % 60}m" if fare.duration_minutes else "—"
    flight_info = f"{fare.airline} ({fare.flight_number})" if fare.flight_number else fare.airline

    lines = [
        f"✈️ <b>Flight Price Drop: {html.escape(origin)} → {html.escape(destination)}</b>",
        f"<i>{html.escape(origin_city)} to {html.escape(destination_city)}</i>",
        "",
        f"💰 <b>Lowest Fare:</b> {html.escape(format_inr(fare.price_inr))}",
        f"🎯 <b>Target Price:</b> {html.escape(format_inr(target_price_inr))} (save {html.escape(format_inr(savings))})",
        f"📅 <b>Travel Date:</b> {html.escape(fare.travel_date)}",
        f"🛫 <b>Airline:</b> {html.escape(flight_info)}",
        f"⏱ <b>Stops / Duration:</b> {html.escape(stops_label)} · {html.escape(duration_label)}",
    ]
    if fare.departure_time and fare.arrival_time:
        lines.append(f"🕒 <b>Times:</b> {html.escape(fare.departure_time)} → {html.escape(fare.arrival_time)}")
    lines.extend(["", f'🔗 <a href="{html.escape(fare.booking_url, quote=True)}">Check fare on Google Flights</a>'])
    return "\n".join(lines)


def send_telegram_message(text: str, bot_token: str | None = None, chat_id: str | None = None) -> bool:
    """Send a Telegram HTML message using Bot API environment variables."""
    token = (bot_token if bot_token is not None else os.environ.get("TELEGRAM_BOT_TOKEN", "")).strip()
    target_chat = (chat_id if chat_id is not None else os.environ.get("TELEGRAM_CHAT_ID", "")).strip()
    if not token or not target_chat:
        log.warning("Telegram credentials not set (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID). Skipping alert.")
        return False

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": target_chat,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    resp = httpx.post(url, json=payload, timeout=15)
    resp.raise_for_status()
    result = resp.json()
    if not result.get("ok"):
        raise RuntimeError(f"Telegram API rejected message: {result}")
    return True


# ---------------------------------------------------------------------------
# History Recording & Demo Seeding
# ---------------------------------------------------------------------------


def record_daily_entry(
    data: dict[str, Any],
    route: dict[str, Any],
    entry: dict[str, Any],
) -> None:
    """Insert or update a route's entry for a given tracked date."""
    route_id = route["id"]
    routes_map = data.setdefault("routes", {})
    bucket = routes_map.setdefault(
        route_id,
        {
            "origin": route["origin"],
            "destination": route["destination"],
            "label": f"{route.get('origin_city', route['origin'])} → {route.get('destination_city', route['destination'])}",
            "history": [],
        },
    )
    history: list[dict[str, Any]] = bucket.setdefault("history", [])

    # Replace existing entry for the same date if re-run today (unless previous live entry is cheaper)
    for idx, existing in enumerate(history):
        if existing.get("date") == entry["date"]:
            if existing.get("source") == "live" and entry.get("source") == "live":
                if existing.get("price_inr") is not None and entry["price_inr"] > existing["price_inr"]:
                    # Keep the true daily lowest price and preserve alert_sent flag
                    existing["alert_sent"] = bool(existing.get("alert_sent") or entry.get("alert_sent"))
                    return
            history[idx] = entry
            break
    else:
        history.append(entry)

    history.sort(key=lambda item: item.get("date", ""))


def generate_demo_data(config: dict[str, Any], days: int = 21) -> dict[str, Any]:
    """Generate realistic clearly-labeled sample data for dashboard previewing."""
    rng = random.Random(42)
    today = datetime.now(IST).replace(hour=9, minute=0, second=0, microsecond=0)

    profiles = {
        "IMF-DEL": {"base": 9150, "spread": 950, "airlines": [("Air India Express", "IX 1523", 1, 340, "21:05", "02:45"), ("IndiGo", "6E 2317", 0, 190, "14:20", "17:30"), ("Air India", "AI 890", 0, 195, "11:45", "15:00")]},
        "DEL-IMF": {"base": 9550, "spread": 1350, "airlines": [("Air India Express", "IX 1522", 1, 330, "05:30", "11:00"), ("Air India", "AI 889", 0, 170, "08:05", "10:55"), ("IndiGo", "6E 6211", 0, 165, "10:15", "13:00")]},
        "IMF-JAI": {"base": 9800, "spread": 1400, "airlines": [("IndiGo", "6E 5142", 1, 395, "09:40", "16:15"), ("Air India Express", "IX 1523", 1, 430, "16:10", "23:20"), ("Air India", "AI 2758", 1, 415, "11:45", "18:40")]},
        "JAI-IMF": {"base": 10650, "spread": 1650, "airlines": [("IndiGo", "6E 6388", 1, 410, "06:15", "13:05"), ("Air India", "AI 492", 1, 455, "07:20", "14:55"), ("Air India Express", "IX 1941", 1, 440, "22:10", "05:30")]},
    }

    data: dict[str, Any] = {
        "metadata": {
            "currency": config.get("currency", "INR"),
            "timezone": config.get("timezone", "Asia/Kolkata"),
            "last_updated": today.isoformat(),
            "source": "sample",
        },
        "routes": {},
    }

    for route in config.get("routes", []):
        route_id = route["id"]
        target = int(route["target_price_inr"])
        profile = profiles.get(
            route_id,
            {"base": target + 600, "spread": 1200, "airlines": [("IndiGo", "6E 101", 1, 320, "09:00", "14:20")]},
        )

        # Gentle realistic wave + noise so sparklines and chart look informative
        current = profile["base"] + rng.randint(-300, 400)
        for offset in range(days - 1, -1, -1):
            day = today - timedelta(days=offset)
            travel_dt = (day + timedelta(days=21)).strftime("%Y-%m-%d")
            step = rng.randint(-550, 520)
            current = int(max(profile["base"] - profile["spread"], min(profile["base"] + profile["spread"], current + step)))
            # Create realistic dips below target occasionally
            if offset in (2, 8, 15) and route_id in ("IMF-DEL", "IMF-JAI"):
                current = min(current, target - rng.randint(140, 480))
            elif offset in (1, 11) and route_id == "DEL-IMF":
                current = min(current, target - rng.randint(80, 320))
            elif offset == 5 and route_id == "JAI-IMF":
                current = min(current, target - rng.randint(120, 390))

            airline, flt_no, stops, duration, dep, arr = rng.choice(profile["airlines"])
            below = current < target
            entry = {
                "date": day.strftime("%Y-%m-%d"),
                "timestamp": day.isoformat(),
                "price_inr": current,
                "target_price_inr": target,
                "travel_date": travel_dt,
                "airline": airline,
                "flight_number": flt_no,
                "stops": stops,
                "duration_minutes": duration,
                "departure_time": dep,
                "arrival_time": arr,
                "booking_url": build_google_flights_url(route["origin"], route["destination"], travel_dt, config.get("currency", "INR")),
                "below_target": below,
                "alert_sent": False,
                "source": "sample",
            }
            record_daily_entry(data, route, entry)

    return data


# ---------------------------------------------------------------------------
# Main Runner
# ---------------------------------------------------------------------------


def run_tracker(
    config_path: Path = DEFAULT_CONFIG_PATH,
    data_path: Path = DEFAULT_DATA_PATH,
    send_alerts: bool = True,
) -> int:
    """Execute one tracking cycle across all enabled routes."""
    config = load_config(config_path)
    data = load_price_data(data_path, config)
    now_ist = datetime.now(IST)
    today_str = now_ist.strftime("%Y-%m-%d")
    delay_sec = float(config.get("request_delay_seconds", 1.5))
    cooldown_hours = float(config.get("alert_cooldown_hours", 12))
    alert_when_equal = bool(config.get("alert_when_equal", False))

    enabled_routes = [r for r in config.get("routes", []) if r.get("enabled", True)]
    if not enabled_routes:
        log.error("No enabled routes found in %s", config_path)
        return 1

    # Clear sample history automatically on the first successful live run
    existing_is_sample = data.get("metadata", {}).get("source") == "sample"
    successes = 0
    failures = 0

    for i, route in enumerate(enabled_routes):
        route_id = route["id"]
        origin = route["origin"]
        destination = route["destination"]
        target_price = int(route["target_price_inr"])
        travel_dates = get_travel_dates(route, config, now_ist)

        log.info("Checking %s (%s -> %s) across dates %s...", route_id, origin, destination, ", ".join(travel_dates))
        fares: list[FareResult] = []
        route_errors: list[str] = []

        for d_idx, travel_date in enumerate(travel_dates):
            if i > 0 or d_idx > 0:
                time.sleep(delay_sec)
            try:
                fare = fetch_lowest_fare(origin, destination, travel_date, config)
                fares.append(fare)
                log.info("  %s: %s via %s (%s)", travel_date, format_inr(fare.price_inr), fare.airline, fare.provider)
            except Exception as exc:
                route_errors.append(str(exc))
                log.warning("  Failed for %s on %s: %s", route_id, travel_date, exc)

        if not fares:
            failures += 1
            log.error("Skipping %s — no fares retrieved (%s)", route_id, "; ".join(route_errors))
            continue

        if existing_is_sample and successes == 0:
            log.info("First live fare collected — clearing previous sample preview data.")
            data["routes"] = {}
            data["metadata"]["source"] = "live"

        best = min(fares, key=lambda f: f.price_inr)
        route_history = data.get("routes", {}).get(route_id, {}).get("history", [])
        below_target = best.price_inr <= target_price if alert_when_equal else best.price_inr < target_price
        alert_sent = False

        if send_alerts and should_send_alert(
            best.price_inr,
            target_price,
            route_history,
            now_ist,
            cooldown_hours=cooldown_hours,
            alert_when_equal=alert_when_equal,
        ):
            msg = format_telegram_message(
                origin=origin,
                destination=destination,
                origin_city=route.get("origin_city", origin),
                destination_city=route.get("destination_city", destination),
                fare=best,
                target_price_inr=target_price,
            )
            try:
                alert_sent = send_telegram_message(msg)
                if alert_sent:
                    log.info("  Telegram alert sent for %s (%s < %s)!", route_id, format_inr(best.price_inr), format_inr(target_price))
            except Exception as exc:
                log.error("  Failed to send Telegram alert for %s: %s", route_id, exc)
        elif below_target and send_alerts:
            log.info("  %s is below target (%s), but within alert cooldown.", route_id, format_inr(best.price_inr))

        entry = {
            "date": today_str,
            "timestamp": now_ist.isoformat(),
            "price_inr": best.price_inr,
            "target_price_inr": target_price,
            "travel_date": best.travel_date,
            "airline": best.airline,
            "flight_number": best.flight_number,
            "stops": best.stops,
            "duration_minutes": best.duration_minutes,
            "departure_time": best.departure_time,
            "arrival_time": best.arrival_time,
            "booking_url": best.booking_url,
            "below_target": below_target,
            "alert_sent": alert_sent,
            "source": "live",
            "provider": best.provider,
        }
        record_daily_entry(data, route, entry)
        successes += 1

    if successes > 0:
        data["metadata"]["currency"] = config.get("currency", "INR")
        data["metadata"]["timezone"] = config.get("timezone", "Asia/Kolkata")
        data["metadata"]["last_updated"] = now_ist.isoformat()
        data["metadata"]["source"] = "live"
        save_price_data(data, data_path)
        log.info("Saved %d route update(s) to %s", successes, data_path)
    else:
        log.error(
            "No routes succeeded (%d failed). Existing data file left unchanged. "
            "Tip: If Google Flights blocks datacenter HTTP requests, set the SERPAPI_API_KEY secret (free tier covers 250 searches/month).",
            failures,
        )
        return 1

    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Track daily lowest flight prices in INR and send Telegram alerts.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH, help="Path to config.json")
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA_PATH, help="Path to data/prices.json")
    parser.add_argument("--no-alerts", action="store_true", help="Skip sending Telegram notifications")
    parser.add_argument("--test-telegram", action="store_true", help="Send a test Telegram message and exit")
    parser.add_argument("--seed-demo", action="store_true", help="Generate sample price history for dashboard preview")
    parser.add_argument("--demo-days", type=int, default=21, help="Number of days to generate with --seed-demo")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    if args.test_telegram:
        now_label = datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST")
        ok = send_telegram_message(
            f"✅ <b>Flight Price Tracker Connected!</b>\n"
            f"Telegram alerts are working as of {html.escape(now_label)}."
        )
        return 0 if ok else 1

    if args.seed_demo:
        config = load_config(args.config)
        demo = generate_demo_data(config, days=args.demo_days)
        save_price_data(demo, args.data)
        log.info("Seeded %d days of sample preview data into %s", args.demo_days, args.data)
        return 0

    return run_tracker(config_path=args.config, data_path=args.data, send_alerts=not args.no_alerts)


if __name__ == "__main__":
    sys.exit(main())
