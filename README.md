# Market open dashboard

A pre-market sentiment dashboard: one red, yellow or green circle per driver of the open
(futures, VIX, dollar, 10Y yield, expected move, gap, econ events, overseas, oil, mega-caps),
plus an overnight ES chart, today's US calendar, world headlines from FinancialJuice, TradingView news and charts,
and a link to Hafnium AI (its terms don't allow showing its content on a public page).

- `fetch.py` pulls quotes from Yahoo Finance and the Forex Factory weekly calendar and writes `site/data.json`.
- `.github/workflows/update.yml` runs it every 5 minutes on weekdays from about 3 AM to 5 PM ET, and every 15 minutes overnight and deploys `site/` to GitHub Pages.
- `monitor/check.py` watches all of this: it starts refreshes that are due, retries failures, and opens a
  `dashboard-incident` issue when something stays broken. `monitor/RUNBOOK.md` says how to respond.
- `worker/worker.js` relays 30-second quotes and starts the monitor every 5 minutes on market days.
- Thresholds live in `fetch.py` (the `k_*` functions) and the table in `site/index.html`.

Run locally: `pip install -r requirements.txt && python fetch.py site/data.json`, then serve `site/`.

GitHub's scheduler skips most 5-minute runs, so the Worker's clock drives the refresh. Quotes may be delayed.
