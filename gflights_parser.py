"""
Google Flights HTTP Parser.

Extract flight data from Google Flights via HTTP using curl_cffi TLS impersonation.
No browser, no Selenium, no Playwright. ~0.3s per query.

Usage:
    from gflights_parser import GoogleFlightsParser

    parser = GoogleFlightsParser()
    flights = parser.search("JFK", "LHR", "2026-08-01", "2026-08-15")
    for f in flights:
        print(f"{f['airline']}  ${f['price']:.2f}  {f['duration_str']}")

Requirements:
    pip install curl_cffi
"""

import re
import json
import time
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed

try:
    from curl_cffi import requests
except ImportError:
    raise ImportError(
        "curl_cffi is required. Install it: pip install curl_cffi"
    )


class GoogleFlightsParser:
    """
    Parse Google Flights data from AF_initDataCallback blocks in the initial HTML.

    Google Flights embeds flight results in JavaScript blocks like:
        AF_initDataCallback({key: 'ds:1', data: [...nested arrays...], ...})

    This parser extracts structured flight data by walking the nested arrays
    and identifying entries by content signature (airline names + airport codes),
    not by brittle array positions.
    """

    # Well-known airline names that appear in Google Flights data worldwide.
    # Used as content signatures to identify flight entries in the nested structure.
    AIRLINE_NAMES = [
        "LATAM", "Latam", "Delta", "American", "United", "Southwest",
        "JetBlue", "Alaska", "Spirit", "Frontier", "Gol", "Azul", "Avianca",
        "Copa", "Aeromexico", "Lufthansa", "Air France", "KLM", "British Airways",
        "Emirates", "Qatar", "Turkish", "Iberia", "TAP", "Swiss", "Austrian",
        "Brussels", "SAS", "Finnair", "Norwegian", "Ryanair", "EasyJet",
        "Vueling", "Wizz", "ITA", "Aegean", "Singapore Airlines", "Cathay",
        "ANA", "JAL", "Korean Air", "Asiana", "China Eastern", "Air China",
        "Qantas", "Air India", "Etihad", "Saudi", "EgyptAir", "Ethiopian",
        "Kenya Airways", "South African", "Royal Air Maroc",
    ]

    # Request settings
    TIMEOUT = 25
    MAX_WORKERS = 5
    JITTER = 0.3  # seconds between requests in scan_range

    def __init__(self, currency="USD", language="en"):
        self.currency = currency
        self.language = language

    # ==================== Public API ====================

    def search(self, origin, dest, depart_date, return_date=None, currency=None):
        """
        Search for flights on a specific date.

        Args:
            origin: IATA airport code (e.g., "JFK")
            dest: IATA airport code (e.g., "LHR")
            depart_date: Departure date as "YYYY-MM-DD"
            return_date: Return date as "YYYY-MM-DD" (omit for one-way)
            currency: Override default currency (e.g., "EUR", "BRL")

        Returns:
            List of flight dicts: {airline, price, duration_min, duration_str}
            Empty list if no flights found or request failed.
        """
        url = self._build_url(origin, dest, depart_date, return_date, currency)
        html = self._fetch(url)
        if not html:
            return []
        return self._parse_html(html, origin, dest)

    def scan_range(self, origin, dest, days=30, currency=None, return_duration=4):
        """
        Scan a range of dates in parallel.

        Args:
            origin: IATA code
            dest: IATA code
            days: Number of days to scan (from tomorrow)
            currency: Override default currency
            return_duration: Default days between departure and return

        Returns:
            Dict: {date_str: [list of flights]} for dates with results
        """
        today = datetime.now().date()
        dates = [
            (today + timedelta(days=i)).strftime("%Y-%m-%d")
            for i in range(1, days + 1)
        ]
        curr = currency or self.currency
        results = {}

        def scan_one(date_str):
            ret = (
                datetime.strptime(date_str, "%Y-%m-%d") + timedelta(days=return_duration)
            ).strftime("%Y-%m-%d")
            return date_str, self.search(origin, dest, date_str, ret, curr)

        with ThreadPoolExecutor(max_workers=self.MAX_WORKERS) as pool:
            futures = {pool.submit(scan_one, d): d for d in dates}
            for fut in as_completed(futures):
                try:
                    date_str, flights = fut.result()
                    if flights:
                        results[date_str] = flights
                except Exception:
                    pass

        return results

    # ==================== Internals ====================

    def _build_url(self, origin, dest, depart, ret, currency):
        """Build Google Flights search URL."""
        curr = currency or self.currency
        q = f"Flights from {origin} to {dest} on {depart}"
        if ret:
            q += f" return {ret}"
        q_encoded = q.replace(" ", "+")
        return (
            f"https://www.google.com/travel/flights?q={q_encoded}"
            f"&curr={curr}&hl={self.language}"
        )

    def _fetch(self, url):
        """
        Fetch URL with TLS impersonation, trying multiple browser fingerprints.

        Returns HTML text or None if all attempts fail.
        """
        for impersonate in ("chrome", "safari", "edge"):
            try:
                r = requests.get(url, impersonate=impersonate, timeout=self.TIMEOUT)
                if r.status_code == 200 and len(r.text) > 10000:
                    # Check it's not a consent/sorry page
                    lower = r.text[:5000].lower()
                    if "consent.google" not in lower and "sorry/index" not in lower:
                        return r.text
            except Exception:
                continue
            time.sleep(self.JITTER)
        return None

    def _parse_html(self, html, origin, dest):
        """
        Extract flight data from AF_initDataCallback blocks.
        """
        # Find all AF_initDataCallback blocks
        blocks = re.findall(
            r"AF_initDataCallback\(\{key:\s*'([^']+)',\s*.*?data:(.*?),\s*sideChannel:",
            html,
            re.S,
        )

        for key, raw in blocks:
            if key != "ds:1":
                continue
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue

            flights = self._walk_for_flights(data, origin, dest)
            if flights:
                return flights

        return []

    def _walk_for_flights(self, data, origin, dest):
        """
        Recursively walk nested arrays/dicts looking for flight entries.

        Identifies flight-like subtrees by content signature:
        - Contains a known airline name
        - Contains both origin and dest airport codes
        - Has a length between 100-1500 chars (individual flight, not aggregate)
        - Contains numeric values in price range
        """
        results = []
        seen = set()

        def walk(obj):
            if isinstance(obj, list):
                text = json.dumps(obj, ensure_ascii=False)

                has_airline = any(a in text for a in self.AIRLINE_NAMES)
                has_route = origin in text and dest in text

                if has_airline and has_route and 100 < len(text) < 1500:
                    flight = self._extract_flight(text, origin, dest)
                    if flight:
                        sig = (flight["airline"], int(flight["price"] * 100))
                        if sig not in seen:
                            seen.add(sig)
                            results.append(flight)
                    return  # Don't descend further into matched entries

                for item in obj:
                    walk(item)

            elif isinstance(obj, dict):
                for v in obj.values():
                    walk(v)

        walk(data)
        return results

    def _extract_flight(self, text, origin, dest):
        """
        Extract structured flight info from a JSON subtree text.
        """
        # Airline — match against known names
        airline = None
        for name in self.AIRLINE_NAMES:
            if f'"{name}"' in text:
                airline = name
                break

        if not airline:
            return None

        # Price: 5-6 digit integers in realistic range (cents)
        # $100 = 10000, $5000 = 500000
        prices = [
            int(p)
            for p in re.findall(r"\b(\d{5,6})\b", text)
            if 10000 <= int(p) <= 500000
        ]

        if not prices:
            return None

        price_cent = min(prices)
        price = price_cent / 100

        # Duration: 3-4 digit integers in realistic range (minutes)
        # 30 min = 30, 10 hours = 600
        durations = [
            int(d)
            for d in re.findall(r"\b(\d{3,4})\b", text)
            if 30 <= int(d) <= 600
        ]

        duration_min = min(durations) if durations else None
        duration_str = (
            f"{duration_min // 60}h {duration_min % 60:02d}m"
            if duration_min
            else None
        )

        return {
            "airline": airline,
            "price": price,
            "duration_min": duration_min,
            "duration_str": duration_str,
        }
