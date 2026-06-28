#!/usr/bin/env python3
"""
Example: Scan 30 days of flights and find the cheapest dates.
"""
from gflights_parser import GoogleFlightsParser
from datetime import datetime

parser = GoogleFlightsParser(currency="USD")

print("Scanning JFK -> LHR, next 30 days...\n")

results = parser.scan_range("JFK", "LHR", days=30, return_duration=7)

if not results:
    print("No results. Google may be rate-limiting or the structure changed.")
    exit(1)

# Sort by cheapest price
cheapest_dates = []
for date, flights in results.items():
    best = min(flights, key=lambda f: f["price"])
    cheapest_dates.append((date, best))

cheapest_dates.sort(key=lambda x: x[1]["price"])

print(f"Found prices for {len(cheapest_dates)} of 30 dates\n")
print(f"{'Date':<12} {'Airline':<18} {'Price':>10} {'Duration':>10}")
print("-" * 52)

for date, flight in cheapest_dates[:10]:
    dt = datetime.strptime(date, "%Y-%m-%d")
    print(
        f"{dt.strftime('%a %d %b'):<12} "
        f"{flight['airline']:<18} "
        f"${flight['price']:>9.2f} "
        f"{flight['duration_str'] or '?':>10}"
    )

best_date, best_flight = cheapest_dates[0]
print(f"\nCheapest: {best_date} — {best_flight['airline']} ${best_flight['price']:.2f}")
