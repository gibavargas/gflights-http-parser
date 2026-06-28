---
name: gflights-http-parser
description: "Parse Google Flights data via HTTP without a browser. Uses curl_cffi TLS impersonation to fetch flight results embedded in AF_initDataCallback blocks — no Selenium, Playwright, or headless browser required. Works for any route, any date range."
version: 1.0.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [google-flights, scraping, curl_cffi, http, parser, no-browser, af_initdatacallback]
    related_skills: [http-scraping-hierarchy]
---

# Google Flights HTTP Parser

## Overview

Google Flights appears to require JavaScript rendering — but it doesn't. The flight results are **embedded in the initial HTML response** inside `AF_initDataCallback` JavaScript blocks. With proper TLS fingerprint impersonation (`curl_cffi`), you get full flight data in a single HTTP request, no browser needed.

**Performance**: ~0.3s per date query (vs 10-25s per page with a headless browser).

## When to Use

- Scraping Google Flights prices for any route
- Building a flight price monitoring/alert system
- Scanning a date range for cheapest fares
- Any application where you need structured Google Flights data without browser overhead

## Prerequisites

```bash
pip install curl_cffi
```

## Core Technique

### Step 1: Build the search URL

```
https://www.google.com/travel/flights?q=Flights+from+ORIGIN+to+DEST+on+YYYY-MM-DD+return+YYYY-MM-DD&curr=USD&hl=en
```

- `ORIGIN` / `DEST`: IATA airport codes (e.g., `JFK`, `LHR`, `GRU`)
- `on`: departure date
- `return`: return date (omit for one-way)
- `curr`: currency code (`USD`, `EUR`, `BRL`, etc.)
- `hl`: language (`en`, `pt-BR`, `es`, etc.)

### Step 2: Fetch with TLS impersonation

```python
from curl_cffi import requests

r = requests.get(url, impersonate="chrome", timeout=25)
```

**Why `curl_cffi` and not `requests`?** Python's `requests` has a distinctive TLS handshake fingerprint (JA3/JA4) that Google's anti-bot systems detect instantly. A `User-Agent: Mozilla/5.0` header does NOT fix this — the detection is at the TLS layer, below HTTP. `curl_cffi` with `impersonate="chrome"` replicates Chrome's exact TLS handshake, so the server treats you as a real Chrome browser while remaining a lightweight HTTP client.

### Step 3: Parse AF_initDataCallback blocks

Google embeds data in script blocks like:

```html
<script>AF_initDataCallback({key: 'ds:1', data: [...nested arrays...], sideChannel: {}});</script>
```

The `ds:1` block contains flight results. The data is a deeply nested JSON array where individual flight entries contain:
- **Airline name** as a string (e.g., `"LATAM"`, `"Delta"`, `"Lufthansa"`)
- **Price** as an integer in the smallest currency unit (cents/centavos): `88042` = $880.42
- **Duration** as an integer in minutes: `105` = 1h45m
- **Airport codes** as strings: `"JFK"`, `"LHR"`

### Step 4: Walk the nested structure

The parser walks the nested arrays looking for subtrees that contain both airline names and airport codes. When it finds a flight-like entry (100-1500 chars with airline + airports + numeric price), it extracts the cheapest price.

## Quick Start

```python
from gflights_parser import GoogleFlightsParser

parser = GoogleFlightsParser()

# Single date search
flights = parser.search("JFK", "LHR", "2026-08-01", "2026-08-15", curr="USD")
for f in flights:
    print(f"{f['airline']:15s} ${f['price']:>8.2f}  {f['duration_str']}")

# Scan a date range
results = parser.scan_range("JFK", "LHR", days=60, curr="USD")
for date, cheapest in sorted(results.items()):
    print(f"{date} {cheapest['airline']:12s} ${cheapest['price']:>8.2f}")
```

## How It Works (Deep Dive)

### The AF_initDataCallback structure

Google Flights SSRs data into the page using `AF_initDataCallback` — a pattern Google uses across many products (Search, Maps, Flights). Each callback registers a keyed data block:

```
AF_initDataCallback({key: 'ds:N', data: [...], sideChannel: {}});
```

For Google Flights, the relevant block is `ds:1`. It's a deeply nested array (not a dict) where position-based indexing matters. The structure varies by query, but flight entries consistently appear as subtrees containing:

1. An airline code + display name (e.g., `["LA", ["LATAM"]]`)
2. Origin/destination airport codes
3. Price as a raw integer (currency's smallest unit)
4. Duration as minutes

### Why walking is necessary

The nesting depth and array positions vary between queries. A rigid `data[2][0][0][2]` path breaks when Google changes the layout. Instead, the parser recursively walks the entire structure and identifies flight entries by **content signatures** (presence of known airline names + airport codes + realistic price ranges), not by position.

### Price extraction heuristic

Prices appear as bare integers in the nested arrays. The parser filters by realistic ranges:
- **5-6 digit integers** (10000 to 500000 in cents = $100 to $5,000)
- Filters out years, timestamps, and other coincidental numbers

### Duration extraction heuristic

- **3-4 digit integers** filtered to 30-600 (realistic flight durations in minutes)
- Converted to `Xh YYm` format for display

### Impersonation fallback

If Chrome impersonation fails (consent page, rate limit), the parser retries with Safari and Edge fingerprints before giving up:

```python
for impersonate in ("chrome", "safari", "edge"):
    r = requests.get(url, impersonate=impersonate, timeout=25)
```

## Parallel Scanning

For date range scanning, use `concurrent.futures.ThreadPoolExecutor`:

```python
from gflights_parser import GoogleFlightsParser
from concurrent.futures import ThreadPoolExecutor, as_completed

parser = GoogleFlightsParser()

def scan_date(date):
    return date, parser.search("JFK", "LHR", date, curr="USD")

dates = ["2026-08-01", "2026-08-02", ...]
with ThreadPoolExecutor(max_workers=5) as pool:
    futures = [pool.submit(scan_date, d) for d in dates]
    for fut in as_completed(futures):
        date, flights = fut.result()
        if flights:
            cheapest = min(flights, key=lambda f: f["price"])
            print(f"{date}: {cheapest['airline']} ${cheapest['price']:.2f}")
```

**Throughput**: 60 dates in ~15 seconds with 5 workers.

## Building a Price Monitor

```python
import json, os
from gflights_parser import GoogleFlightsParser

STATE_FILE = "price_state.json"
parser = GoogleFlightsParser()

def check_drops(origin, dest, days=60, curr="USD"):
    results = parser.scan_range(origin, dest, days=days, curr=curr)
    current = {d: min(f["price"] for f in flights) for d, flights in results.items()}

    previous = {}
    if os.path.exists(STATE_FILE):
        previous = json.load(open(STATE_FILE))

    json.dump(current, open(STATE_FILE, "w"))

    if not previous:
        return []  # first run

    drops = []
    for date, price in current.items():
        if date in previous and previous[date] > price:
            drop_pct = ((previous[date] - price) / previous[date]) * 100
            if drop_pct >= 5:
                drops.append({"date": date, "old": previous[date], "new": price, "drop_pct": drop_pct})

    return sorted(drops, key=lambda d: d["drop_pct"], reverse=True)
```

## Limitations

- **Google can change the AF_initDataCallback structure** at any time. The content-signature walking approach is resilient to position changes but could break if Google stops embedding the data in `ds:1`.
- **Rate limiting**: Google may return consent/redirect pages if too many requests come from the same IP. Use 5 workers max, add jitter between batches.
- **No seat availability or fare class**: The embedded data shows prices and basic flight info, not seat maps or fare classes.
- **Round-trip prices**: Google shows round-trip totals by default. One-way prices require a different URL format.

## Common Pitfalls

1. **Using `requests` instead of `curl_cffi`** — the #1 mistake. TLS fingerprint detection blocks you before the HTTP layer even matters. Always use `curl_cffi` with `impersonate=`.

2. **Hardcoding array paths** (`data[2][0][0]`) — these break when Google changes the layout. Walk by content signature instead.

3. **Parsing prices as dollars** — prices are in the currency's smallest unit (cents). Divide by 100.

4. **Missing the `ds:1` filter** — Google embeds multiple AF_initDataCallback blocks (`ds:0`, `ds:1`, `ds:2`, etc.). Only `ds:1` has flight data.

5. **No rate limiting** — hammering Google with 50 parallel requests will get you rate-limited. Stick to 5 workers with 0.5s jitter.

6. **Forgetting `curr=` and `hl=`** — without these, Google may default to a different currency/language, giving unexpected prices.

## Verification Checklist

- [ ] Using `curl_cffi` with `impersonate="chrome"` (not `requests`)
- [ ] Filtering for `ds:1` block only
- [ ] Walking by content signature (airline names + airport codes), not array positions
- [ ] Prices divided by 100 (cents to currency units)
- [ ] Duration filtered to realistic range (30-600 minutes)
- [ ] Max 5 parallel workers with jitter
- [ ] Handles consent/redirect pages gracefully
- [ ] Falls back to different impersonation targets if blocked
