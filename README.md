# gflights-http-parser

Parse Google Flights data via HTTP — **no browser required**.

Google Flights embeds flight results in `AF_initDataCallback` JavaScript blocks within the initial HTML response. With [`curl_cffi`](https://github.com/lexiforest/curl_cffi) TLS impersonation, you get structured flight data in a single lightweight HTTP request instead of launching a headless browser.

## Performance

| Method | Time per query | Memory |
|--------|---------------|--------|
| This parser (HTTP) | **~0.3s** | ~20MB |
| Headless browser (Playwright/Selenium) | 10-25s | 200-500MB |

## Why not `requests`?

Python's `requests` library has a distinctive TLS handshake fingerprint (JA3/JA4) that Google detects instantly. Setting `User-Agent: Mozilla/5.0` doesn't help — the detection happens at the TLS layer, below HTTP. `curl_cffi` with `impersonate="chrome"` replicates Chrome's exact TLS fingerprint, so the server sees a real Chrome connection while you stay on lightweight HTTP.

## Install

```bash
pip install curl_cffi
```

Then clone this repo or copy `gflights_parser.py` into your project.

## Quick Start

```python
from gflights_parser import GoogleFlightsParser

parser = GoogleFlightsParser(currency="USD")

# Single date
flights = parser.search("JFK", "LHR", "2026-08-01", "2026-08-15")
for f in flights:
    print(f"{f['airline']}  ${f['price']:.2f}  {f['duration_str']}")

# Scan 60 days in parallel
results = parser.scan_range("JFK", "LHR", days=60, return_duration=7)
for date, flights in sorted(results.items()):
    cheapest = min(flights, key=lambda f: f["price"])
    print(f"{date}: {cheapest['airline']} ${cheapest['price']:.2f}")
```

Run the example:

```bash
python3 example.py
```

## How It Works

### The core insight

Google Flights is NOT a pure client-side rendered (CSR) app. While it uses React/JS for interactivity, the initial server response includes flight data embedded in `<script>` blocks:

```html
<script>AF_initDataCallback({key: 'ds:1', data: [...], sideChannel: {}});</script>
```

The `ds:1` block contains a deeply nested JSON array with all flight results for the query. You don't need to execute JavaScript to read it — it's in the HTML source.

### Content-signature walking

The nesting depth and array positions vary between queries. Instead of hardcoding paths like `data[2][0][0][2]` (which breaks when Google changes the layout), the parser recursively walks the entire structure and identifies flight entries by their **content signature**:

- Contains a known airline name (e.g., `"Delta"`, `"Lufthansa"`)
- Contains both origin and destination airport codes
- Has a realistic length (100-1500 chars — individual flight, not aggregate)
- Contains numeric values in price/duration ranges

This approach is resilient to structural changes.

### Price extraction

Prices are stored as integers in the currency's smallest unit (cents/centavos):
- `88042` → $880.42
- Filter: 5-6 digit integers between 10000 ($100) and 500000 ($5000)

### Duration extraction

Durations are stored as integers in minutes:
- `105` → 1h 45m
- Filter: 3-4 digit integers between 30 and 600

## API Reference

### `GoogleFlightsParser(currency="USD", language="en")`

Create a parser instance.

| Parameter | Default | Description |
|-----------|---------|-------------|
| `currency` | `"USD"` | Default currency code (`USD`, `EUR`, `BRL`, `GBP`, etc.) |
| `language` | `"en"` | Response language (`en`, `pt-BR`, `es`, `de`, etc.) |

### `.search(origin, dest, depart_date, return_date=None, currency=None)`

Search flights for a specific date.

Returns a list of flight dicts:

```python
{
    "airline": "Delta",        # Airline display name
    "price": 880.42,           # Price in currency units (not cents)
    "duration_min": 105,       # Flight duration in minutes
    "duration_str": "1h 45m",  # Human-readable duration
}
```

### `.scan_range(origin, dest, days=30, currency=None, return_duration=4)`

Scan multiple dates in parallel (5 workers).

Returns a dict: `{date_str: [list of flights]}`

## Building a Price Monitor

```python
import json, os
from gflights_parser import GoogleFlightsParser

parser = GoogleFlightsParser(currency="USD")
STATE = "prices.json"

results = parser.scan_range("JFK", "LHR", days=60, return_duration=7)
current = {d: min(f["price"] for f in flights) for d, flights in results.items()}

previous = json.load(open(STATE)) if os.path.exists(STATE) else {}
json.dump(current, open(STATE, "w"))

drops = []
for date, price in current.items():
    if date in previous and previous[date] > price:
        pct = (previous[date] - price) / previous[date] * 100
        if pct >= 5:
            drops.append(f"{date}: ${previous[date]:.0f} -> ${price:.0f} (-{pct:.0f}%)")

if drops:
    print("Price drops:\n" + "\n".join(drops))
```

## Hermes Skill

This repo doubles as a [Hermes Agent](https://github.com/nousresearch/hermes-agent) skill. Copy the `SKILL.md` file into your `~/.hermes/skills/research/gflights-http-parser/` directory and Hermes will automatically load the methodology when you need to scrape flight data.

See the `SKILL.md` for the full technique documentation, decision flowchart, and common pitfalls.

## Limitations

- Google can change the `AF_initDataCallback` structure at any time. The content-signature approach is resilient but not immune.
- Rate limiting: stick to ≤5 parallel workers. Add jitter between batches.
- No seat maps, fare classes, or baggage info — just prices, airlines, and durations.
- One-way searches require omitting the `return` parameter (prices may differ).

## Contributing

If the parser breaks (Google changes structure), the fix is usually in `_walk_for_flights` or `_extract_flight` — adjust the content signatures or numeric filters. PRs welcome.

## License

MIT — see [LICENSE](LICENSE).

## Acknowledgments

The core insight — *"ask where the data comes from, not how to render the page"* — applies to far more than Google Flights. Before reaching for Selenium/Playwright, check the page source: you might find the data is already there.
