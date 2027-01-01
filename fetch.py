"""Fetch pre-market data and write site/data.json for the dashboard.

Runs on a schedule in GitHub Actions. Every metric is scored green (g),
yellow (y) or red (r) with the thresholds shown on the page.
"""
import io
import json
import math
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import yfinance as yf

ET = ZoneInfo("America/New_York")
OUT = sys.argv[1] if len(sys.argv) > 1 else "site/data.json"
SP500_URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
CAL_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
PUBLISHED_URL = "https://arsinghani.github.io/Market-sentiment-dash/data.json"
MIN_METRICS = 6  # with fewer than this, fail the run so the last good page stays up
CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/"
MAX_PRICE_DAYS = 5  # a backup price older than this (longer than any holiday weekend) counts as no data
NAMES = dict(es="S&P futures", nq="Nasdaq futures", vix="VIX", breadth="Breadth", dxy="Dollar (DXY)", tnx="10Y yield",
             em="Expected move", gap="Gap", econ="Econ events", os="Overseas", oil="Oil (WTI)", earn="Mega-caps")
PROXY = {"ES=F": "SPY", "NQ=F": "QQQ", "CL=F": "USO"}  # funds that track each future and trade from 4 AM to 8 PM ET
MEGA = ["NVDA", "AAPL", "MSFT", "AMZN", "GOOGL", "META", "TSLA", "AVGO"]
TIER1 = ("CPI", "Non-Farm", "Nonfarm", "FOMC", "Federal Funds", "PCE", "GDP", "Unemployment Rate", "Fed Chair")


def pct(a, b):
    return (a - b) / b * 100 if b else 0.0


def sign(x, d=2, unit="%"):
    return f"{'+' if x >= 0 else '−'}{abs(x):.{d}f}{unit}"


def num(x, d=0):
    return f"{x:,.{d}f}"


def bars(sym, days="5d", interval="5m"):
    df = yf.Ticker(sym).history(period=days, interval=interval, prepost=True)
    if df.empty:
        raise RuntimeError(f"no data for {sym}")
    df.index = df.index.tz_convert(ET)
    return df


def prev_close(sym):
    """Last daily close before today (ET)."""
    d = yf.Ticker(sym).history(period="10d", interval="1d")
    d.index = d.index.tz_convert(ET) if d.index.tz else d.index.tz_localize(ET)
    today = datetime.now(ET).date()
    d = d[[i.date() < today for i in d.index]]
    return float(d["Close"].iloc[-1])


def last(sym):
    return float(bars(sym, "2d")["Close"].dropna().iloc[-1])


def change(sym):
    p, l = prev_close(sym), last(sym)
    return l, pct(l, p), p


def daily(sym, day):
    """Backup for when Yahoo's intraday bars are missing: the last price against the close before the session dated `day`.

    When nothing has traded in that session (holidays, weekends) this is the last price, unchanged, with its time.
    """
    r = requests.get(CHART_URL + sym, params=dict(interval="1d", range="10d"), timeout=20, headers={"User-Agent": "Mozilla/5.0"})
    r.raise_for_status()
    res = r.json()["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    rows = [(datetime.fromtimestamp(t, ET).date(), h, lo, c) for t, h, lo, c in zip(res["timestamp"], q["high"], q["low"], q["close"])
            if None not in (h, lo, c)]
    before = [x for x in rows if x[0] < day]
    meta = res["meta"]
    at = datetime.fromtimestamp(meta["regularMarketTime"], ET)
    if not before or day - at.date() > timedelta(days=MAX_PRICE_DAYS):
        raise RuntimeError(f"no intraday or daily data for {sym}")
    traded = rows[-1][0] == day
    if not traded and at.date() < day and at.hour >= 18 and before[-1][0] == at.date():
        raise RuntimeError(f"no previous close for {sym}")  # evening trades are mixed into the finished day's bar
    price = float(meta["regularMarketPrice"])
    out = dict(last=price, asof=int(meta["regularMarketTime"]), close=float(before[-1][3]))
    for hi, lo in (rows[-1][1:3], (meta.get("regularMarketDayHigh"), meta.get("regularMarketDayLow"))) if traded else ():
        if hi and lo and lo <= price <= hi:  # Yahoo sends 0 for the range during some outages
            out.update(hi=float(hi), lo=float(lo))
            break
    return out


def follow_proxy(d, sym):
    """Yahoo's daily price can be an hour old. Move it by what the matching fund has done since."""
    closes = bars(PROXY[sym], "2d")["Close"].dropna()
    asof = datetime.fromtimestamp(d["asof"], ET)
    then = closes[closes.index <= asof]
    if then.empty or asof - then.index[-1] > timedelta(minutes=15) or closes.index[-1] <= asof:
        return d  # the fund wasn't trading at that time, or has nothing newer
    return {**d, "last": d["last"] * float(closes.iloc[-1] / then.iloc[-1]),
            "asof": int(closes.index[-1].timestamp()), "est": PROXY[sym]}


# ---------- scoring rules (keep in sync with the table on the page) ----------
def k_fut(c):
    return "g" if c > 0.25 else "r" if c < -0.25 else "y"


def k_vix(v):
    return "g" if v < 15 else "y" if v <= 20 else "r"


def k_dxy(c):
    return "r" if c > 0.3 else "g" if c < -0.3 else "y"


def k_tnx(bp):
    return "r" if bp > 5 else "y" if bp >= 2 else "g"


def k_oil(c):
    a = abs(c)
    return "g" if a < 2 else "y" if a <= 4 else "r"


def session_window(df, now):
    """ES bars since the current session opened (6 PM ET) and the 4 PM ET close before it."""
    start = now.replace(hour=18, minute=0, second=0, microsecond=0)
    if now < start:
        start -= timedelta(days=1)
    while start.weekday() in (4, 5):  # no session opens Friday or Saturday evening
        start -= timedelta(days=1)
    close_day = start - timedelta(days=2) if start.weekday() == 6 else start
    cut = close_day.replace(hour=16, minute=0)
    on = df[df.index >= start]
    before = df[df.index <= cut]["Close"].dropna()
    close4 = float(before.iloc[-1]) if not before.empty else float(df["Close"].dropna().iloc[0])
    if on.empty:
        on = df.tail(1)
    return on, close4


def failing_since(errors, now_ts):
    """When each failing feed first failed, carried over from the published page."""
    names = [e.split(":")[0] for e in errors]
    if not names:
        return {}
    try:
        before = requests.get(PUBLISHED_URL, timeout=20).json().get("failing", {})
    except Exception:
        before = {}
    return {n: before.get(n, now_ts) for n in names}


def main():
    now = datetime.now(ET)
    metrics, errors = [], []
    backups = {}  # symbols read from the daily backup, reported so a long outage still raises an incident

    def safe(fn):
        backups.clear()
        try:
            fn()
            if backups:
                errors.append(f"{fn.__name__}: no intraday data for {', '.join(backups)}, using daily prices")
        except Exception as e:  # one bad feed should not blank the page
            errors.append(f"{fn.__name__}: {e}")

    es = {}
    base = {}

    def backup(sym, day=None):
        d = daily(sym, day or now.date())
        if sym in PROXY:
            try:
                d = follow_proxy(d, sym)
            except Exception:
                pass  # keep the older price, which the page labels with its time
        backups[sym] = d
        return d

    def why(sym, text):
        fund = backups.get(sym, {}).get("est")
        return f"Estimated from {fund}, futures feed down" if fund else text

    def quote(sym):
        """Last price, % change, previous close, and the price's time if it came from the backup."""
        try:
            return *change(sym), None
        except Exception:
            d = backup(sym)
            return d["last"], pct(d["last"], d["close"]), d["close"], d["asof"]

    def session(sym):
        """The futures session since 6 PM ET against the 4 PM close before it."""
        try:
            df = bars(sym, "5d")
        except Exception:
            evening = now.hour >= 18 and now.weekday() not in (4, 5)  # the next day's session has started
            return backup(sym, now.date() + timedelta(days=1) if evening else None)
        on, close4 = session_window(df, now)
        return dict(last=float(df["Close"].dropna().iloc[-1]), close=close4, hi=float(on["High"].max()), lo=float(on["Low"].min()),
                    path=[[int(t.timestamp()), round(float(v), 2)] for t, v in on["Close"].dropna().iloc[::3].items()])

    def futures():
        es.update(session("ES=F"))
        l, close4 = es["last"], es["close"]
        c = pct(l, close4)
        ref = "previous close" if "asof" in es else "4 PM ET"
        rng = f" Overnight range {num(es['lo'])} to {num(es['hi'])}." if "hi" in es else ""
        metrics.append(dict(id="es", name="S&P futures", v=sign(c), sub=f"ES {num(l)}", k=k_fut(c), asof=es.get("asof"),
                            why=why("ES=F", "Change vs. yesterday's 4 PM close"),
                            more=f"ES {num(l)} vs. {num(close4)} at {ref}, {sign(l - close4, 0, ' pts')}.{rng}"))
        nq = session("NQ=F")
        nl, nclose = nq["last"], nq["close"]
        nc = pct(nl, nclose)
        base.update({"ES=F": close4, "NQ=F": nclose})
        metrics.append(dict(id="nq", name="Nasdaq futures", v=sign(nc), sub=f"NQ {num(nl)}", k=k_fut(nc), asof=nq.get("asof"),
                            why=why("NQ=F", "Tech leading" if nc > c else "Tech lagging"),
                            more=f"NQ {num(nl)} vs. {num(nclose)} at {ref}."))

    vix = {}

    def vixm():
        l, c, p, at = quote("^VIX")
        vix["v"] = l
        base["^VIX"] = p
        metrics.append(dict(id="vix", name="VIX", v=f"{l:.1f}", sub=sign(l - p, 1, ""), k=k_vix(l), asof=at,
                            why={"g": "Calm, under 15", "y": "15 to 20 is the caution zone", "r": "Fear, over 20"}[k_vix(l)],
                            more=f"VIX {l:.2f}, previous close {p:.2f}."))

    def dollar():
        l, c, p, at = quote("DX-Y.NYB")
        base["DX-Y.NYB"] = p
        metrics.append(dict(id="dxy", name="Dollar (DXY)", v=f"{l:.1f}", sub=sign(c), k=k_dxy(c), asof=at,
                            why={"r": "Rising dollar is a headwind", "g": "Falling dollar is a tailwind", "y": "Dollar flat"}[k_dxy(c)],
                            more=f"DXY {l:.2f} vs. {p:.2f} previous close."))

    def tenyear():
        l, c, p, at = quote("^TNX")
        base["^TNX"] = p
        bp = (l - p) * 100
        metrics.append(dict(id="tnx", name="10Y yield", v=f"{l:.2f}%", sub=sign(bp, 0, " bps"), k=k_tnx(bp), asof=at,
                            why={"r": "Jump over 5 bps", "y": "Up 2 to 5 bps", "g": "Yields steady or lower"}[k_tnx(bp)],
                            more=f"10-year at {l:.3f}% vs. {p:.3f}% previous close."))

    def expected():
        if not es:
            raise RuntimeError("needs ES")
        try:
            iv = last("^VIX1D")
            src = "VIX1D"
        except Exception:
            iv, src = vix.get("v") or last("^VIX"), "VIX"
        em = es["close"] * iv / 100 / math.sqrt(252)
        off = es["last"] - es["close"]
        r = abs(off) / em if em else 0
        k = "g" if r <= 0.5 else "y" if r <= 1 else "r"
        es.update(em=em, em_src=src)
        metrics.append(dict(id="em", name="Expected move", v=f"±{em:.0f}", sub=f"±{em / es['close'] * 100:.2f}%", k=k, asof=es.get("asof"),
                            why={"g": "Open in the middle of the range", "y": "Open in the outer quarter", "r": "Open outside the range"}[k],
                            more=f"From {src} {iv:.1f}: ES {num(es['close'] - em)} to {num(es['close'] + em)}. Price is using {r * 100:.0f}% of the move."))

    def gap():
        if not es:
            raise RuntimeError("needs ES")
        g = pct(es["last"], es["close"])
        if "hi" not in es:
            metrics.append(dict(id="gap", name="Gap", v=sign(g, 1), sub="no range", k="y", asof=es.get("asof"),
                                why="Overnight high/low unavailable", more=f"ES now {num(es['last'])}. The overnight range is missing from the feed."))
            return
        l, hi, lo = es["last"], es["hi"], es["lo"]
        span = hi - lo or 1
        beyond = max(pct(l, hi), pct(lo, l), 0)
        k = "r" if beyond >= 0.3 else "y" if (l - lo) / span > 0.9 or (l - lo) / span < 0.1 else "g"
        where = "at overnight high" if (l - lo) / span > 0.9 else "at overnight low" if (l - lo) / span < 0.1 else "inside range"
        metrics.append(dict(id="gap", name="Gap", v=sign(g, 1), sub=where, k=k, asof=es.get("asof"),
                            why={"g": "Inside overnight high/low", "y": "Pressing an overnight extreme", "r": "Beyond overnight range"}[k],
                            more=f"Overnight range {num(lo)} to {num(hi)}, now {num(l)}."))

    events = []

    def econ():
        data = requests.get(CAL_URL, timeout=20, headers={"User-Agent": "market-dashboard"}).json()
        today = now.date()
        for e in data:
            if e.get("country") != "USD" or e.get("impact") not in ("High", "Medium"):
                continue
            t = datetime.fromisoformat(e["date"]).astimezone(ET)
            if t.date() != today:
                continue
            tier1 = e["impact"] == "High" and any(w.lower() in e["title"].lower() for w in TIER1)
            events.append(dict(t=t.strftime("%-I:%M"), ts=int(t.timestamp()), k="r" if tier1 else "y" if e["impact"] == "High" else "y",
                               n=e["title"], s=" · ".join(x for x in [f"Forecast {e['forecast']}" if e.get("forecast") else "",
                                                                       f"Prior {e['previous']}" if e.get("previous") else "",
                                                                       f"Actual {e['actual']}" if e.get("actual") else ""] if x)))
        events.sort(key=lambda x: x["ts"])
        k = "r" if any(e["k"] == "r" for e in events) else "y" if events else "g"
        top = next((e for e in events if e["k"] == "r"), events[0] if events else None)
        metrics.append(dict(id="econ", name="Econ events", v=(top["n"].split()[0] if top else "None"), sub=(top["t"] + " ET" if top else "quiet day"), k=k,
                            why={"r": "Tier 1 release today", "y": "Tier 2 data or Fed speaker", "g": "Nothing major"}[k],
                            more="; ".join(f"{e['t']} {e['n']}" for e in events) or "No high or medium impact US events today."))

    def overseas():
        idx = {"Nikkei": "^N225", "Hang Seng": "^HSI", "DAX": "^GDAXI", "FTSE": "^FTSE"}
        ch = {}
        for n, s in idx.items():
            try:
                ch[n] = change(s)[1]
            except Exception:
                pass
        asia = [ch[n] for n in ("Nikkei", "Hang Seng") if n in ch]
        eu = [ch[n] for n in ("DAX", "FTSE") if n in ch]
        a, e = (sum(asia) / len(asia) if asia else 0), (sum(eu) / len(eu) if eu else 0)
        k = "g" if a > 0 and e > 0 else "r" if a < -0.5 and e < -0.5 else "y"
        metrics.append(dict(id="os", name="Overseas", v={"g": "Up", "r": "Down", "y": "Mixed"}[k],
                            sub=f"Asia {sign(a, 1)} / EU {sign(e, 1)}", k=k,
                            why={"g": "Asia and Europe both up", "r": "Asia and Europe both down", "y": "Mixed overseas"}[k],
                            more=", ".join(f"{n} {sign(c)}" for n, c in ch.items())))

    def oil():
        l, c, p, at = quote("CL=F")
        base["CL=F"] = p
        metrics.append(dict(id="oil", name="Oil (WTI)", v=f"${l:.2f}", sub=sign(c, 1), k=k_oil(c), asof=at,
                            why=why("CL=F", {"g": "Within ±2%", "y": "Move of 2 to 4%", "r": "Move over 4%"}[k_oil(c)]),
                            more=f"WTI {l:.2f} vs. {p:.2f} previous settle."))

    def mega():
        ch = {}
        for s in MEGA:
            try:
                ch[s] = change(s)[1]
            except Exception:
                pass
        if not ch:
            raise RuntimeError("no mega-cap quotes")
        avg = sum(ch.values()) / len(ch)
        lead = max(ch, key=lambda s: abs(ch[s]))
        k = "g" if avg > 0.3 else "r" if avg < -1 else "y"
        metrics.append(dict(id="earn", name="Mega-caps", v=lead, sub=sign(ch[lead], 1) + " pre", k=k,
                            why=f"Average {sign(avg, 1)} across {len(ch)} names",
                            more=", ".join(f"{s} {sign(c, 1)}" for s, c in sorted(ch.items(), key=lambda x: -x[1]))))

    def breadth():
        html = requests.get(SP500_URL, timeout=20, headers={"User-Agent": "Mozilla/5.0 (market-dashboard)"}).text
        syms = [str(x).replace(".", "-") for x in pd.read_html(io.StringIO(html))[0]["Symbol"]]
        intra = yf.download(syms, period="2d", interval="5m", prepost=True, progress=False, threads=True, auto_adjust=True)["Close"]
        intra.index = intra.index.tz_convert(ET)
        day = intra.index[-1].date()
        today = intra[[i.date() == day for i in intra.index]]
        last = today.ffill().iloc[-1]
        daily = yf.download(syms, period="1y", interval="1d", progress=False, threads=True, auto_adjust=True)["Close"]
        hist = daily[[i.date() < day for i in daily.index]].dropna(how="all")
        prev = hist.iloc[-1]
        ch = (last / prev - 1).dropna()
        adv, dec = int((ch > 0).sum()), int((ch < 0).sum())
        tot = adv + dec
        share = adv / tot * 100 if tot else 50
        now_px = last.fillna(prev)
        a50 = float((now_px > hist.tail(50).mean()).mean() * 100)
        a200 = float((now_px > hist.tail(200).mean()).mean() * 100)
        rsp, spy = change("RSP")[1], change("SPY")[1]
        k = "y" if tot < 50 else "g" if share >= 60 else "r" if share <= 40 else "y"
        why = "Too few pre-market trades to judge" if tot < 50 else {"g": "Most stocks rising", "r": "Most stocks falling", "y": "Split market"}[k]
        metrics.append(dict(id="breadth", name="Breadth", v=f"{share:.0f}%", sub=f"{adv} up / {dec} down", k=k, why=why,
                            more=f"S&P 500 stocks advancing: {adv}, declining: {dec} ({tot} of {len(syms)} traded). "
                                 f"{a50:.0f}% are above their 50-day average and {a200:.0f}% above their 200-day. "
                                 f"Equal-weight RSP {sign(rsp)} vs. SPY {sign(spy)}: "
                                 + ("the average stock is keeping up." if rsp >= spy else "the rally is narrow, led by the biggest names.")))

    for fn in (futures, vixm, dollar, tenyear, expected, gap, econ, overseas, oil, mega, breadth):
        safe(fn)

    order = ["es", "nq", "vix", "breadth", "dxy", "tnx", "em", "gap", "econ", "os", "oil", "earn"]
    working = len(metrics)
    have = {m["id"] for m in metrics}
    metrics += [dict(id=i, name=NAMES[i], v="–", sub="no data", k="x", why="Source is down, retrying",
                     more="The data source isn't responding. This fills in by itself when it returns.") for i in order if i not in have]
    metrics.sort(key=lambda m: order.index(m["id"]))
    out = dict(updated=int(now.timestamp()), updated_et=now.strftime("%a %b %-d, %-I:%M %p ET"),
               metrics=metrics, events=events, es=es, base=base, errors=errors, failing=failing_since(errors, int(now.timestamp())))
    with open(OUT, "w") as f:
        json.dump(out, f, separators=(",", ":"))
    print(f"wrote {working} metrics, {len(events)} events, {len(errors)} errors")
    for e in errors:
        print("  ", e)
    if working < MIN_METRICS:
        sys.exit(f"only {working} metrics, need {MIN_METRICS}")


if __name__ == "__main__":
    main()
