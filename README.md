# Market open dashboard

A pre-market sentiment dashboard: one red, yellow or green circle per driver of the open
(futures, VIX, dollar, 10Y yield, expected move, gap, econ events, overseas, oil, mega-caps),
plus an overnight ES chart, today's US calendar and TradingView charts.

- `fetch.py` pulls quotes from Yahoo Finance and the Forex Factory weekly calendar and writes `site/data.json`.
- `.github/workflows/update.yml` runs it every 5 minutes on weekdays from about 3 AM to 5 PM ET, and every 15 minutes overnight and deploys `site/` to GitHub Pages.
- Thresholds live in `fetch.py` (the `k_*` functions) and the table in `site/index.html`.

Run locally: `pip install -r requirements.txt && python fetch.py site/data.json`, then serve `site/`.

GitHub's scheduler can run a few minutes late at busy times. Quotes may be delayed.
