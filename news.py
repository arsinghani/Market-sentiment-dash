"""World news that can move stocks, from the GDELT Project (https://www.gdeltproject.org/).

GDELT publishes a file every 15 minutes listing the news articles it has just seen worldwide. Its terms
allow any use, including republishing, with a citation and a link, which the page shows.
We keep headlines from the outlets in SOURCES that match TOPICS, drop repeats, and sort newest first.
"""
import html
import io
import re
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone

# the same bucket as data.gdeltproject.org, but over HTTPS
BASE = "https://storage.googleapis.com/data.gdeltproject.org/gdeltv2/"
STEP = timedelta(minutes=15)
MAX_FILES = 16    # 4 hours of catch-up at most in one run, about 3 MB a file
KEEP_H = 24
KEEP_ITEMS = 60

SOURCES = {
    "aa.com.tr": "Anadolu", "abcnews.go.com": "ABC News", "aljazeera.com": "Al Jazeera", "apnews.com": "AP",
    "asia.nikkei.com": "Nikkei Asia", "axios.com": "Axios", "bbc.co.uk": "BBC", "bbc.com": "BBC", "bloomberg.com": "Bloomberg",
    "business-standard.com": "Business Standard", "businesstimes.com.sg": "Business Times", "cbsnews.com": "CBS News",
    "channelnewsasia.com": "CNA", "cnbc.com": "CNBC", "cnn.com": "CNN", "dw.com": "DW",
    "economist.com": "The Economist", "euronews.com": "Euronews", "finance.yahoo.com": "Yahoo Finance", "forbes.com": "Forbes",
    "fortune.com": "Fortune", "foxbusiness.com": "Fox Business", "france24.com": "France 24", "ft.com": "Financial Times",
    "hellenicshippingnews.com": "Hellenic Shipping News", "independent.co.uk": "The Independent", "investinglive.com": "investingLive",
    "investors.com": "Investor's Business Daily", "japantimes.co.jp": "Japan Times", "jpost.com": "Jerusalem Post",
    "kitco.com": "Kitco", "koreaherald.com": "Korea Herald", "livemint.com": "Mint", "marketwatch.com": "MarketWatch",
    "mining.com": "Mining.com", "nbcnews.com": "NBC News", "nikkei.com": "Nikkei", "npr.org": "NPR", "nytimes.com": "New York Times",
    "oilprice.com": "OilPrice", "politico.com": "Politico", "politico.eu": "Politico", "reuters.com": "Reuters",
    "rttnews.com": "RTTNews", "scmp.com": "SCMP", "straitstimes.com": "Straits Times", "taipeitimes.com": "Taipei Times",
    "theguardian.com": "The Guardian", "thehill.com": "The Hill", "washingtonpost.com": "Washington Post", "wsj.com": "WSJ",
}

TOPICS = re.compile(r"""\b(
    stock\ markets?|stocks|equities|wall\ st(reet)?|nasdaq|dow\ jones|s&p\ 500|futures|nikkei|kospi|hang\ seng|dax|ftse|stoxx|sell-?off
  | bonds?|yields?|treasur(y|ies)|fed|fomc|federal\ reserve|ecb|bank\ of\ (japan|england|korea|canada)|boj|boe|pboc|rba|central\ banks?
  | interest\ rates?|rate\ (cut|hike|decision)s?|inflation|cpi|pce|gdp|payrolls|jobs\ report|jobless|unemployment|recession|debt\ ceiling
  | tariffs?|trade\ (war|deal|talks|deficit|surplus)|sanctions?|export\ (ban|bill|control|curb)s?|antitrust|government\ shutdown
  | opec\+?|oil|crude|brent|lng|natural\ gas|gas\ prices|hormuz|red\ sea|suez|gold|copper|dollar|yen|yuan|euro|currency
  | missiles?|air\s?strikes?|(us|u\.s\.|israeli?|russian?|iran(ian)?|chinese)\ (strikes?|attacks?)|ceasefire|invasion|invades?|blockade|nuclear|coup|martial\ law|taiwan
  | chip(s|makers?)?|semiconductors?|nvidia|tsmc|apple|microsoft|amazon|alphabet|google|meta|tesla|broadcom|openai|anthropic
  | earnings|profit\ warning|bankruptcy|bailout|credit\ rating|downgrades?|default|cyber\s?attack|pandemic|earthquake
)\b""", re.I | re.X)

# stock tips, single small caps, lifestyle and archive pages
NOISE = re.compile(r"""\b(NASDAQ|NYSE|BSE|NSE|OTC\w*):|\b(is|are)\b.*\b(a\ buy|buy\ now)|stocks?\ to\ (buy|watch|sell)|should\ you\ (buy|sell)
  | rupee|paise|nifty|sensex|\bfpis?\b|delhi|mumbai|household\ budget|nuclear\ (power\ )?(plant|submarine)
  | price\ target|shareholder\ alert|class\ action|horoscope|recipe|best\ .*\ deals|how\ to\ watch|box\ office|premier\ league|podcast|quiz
  | \b(opinion|editorial|letters?)\s*[:|]|olive\ oil|gold\ medal|air\ fryer|gold\ (rate|price)s?\ today|chocolate|potato|ipo\ (gmp|allotment)""", re.I | re.X)
STOP = set("a an and are as at be by for from has have in into is it its new of on over says say said that the to up us u s was what why will with after amid how".split())


def words(title):
    return {w for w in re.findall(r"[a-z0-9]+", title.lower()) if w not in STOP}


def same_story(a, b):
    """True when two headlines share most of their words."""
    return len(a & b) >= 0.6 * max(1, min(len(a), len(b)))


def parse(text):
    """Matching articles in one GDELT file: tab-separated, one article a line."""
    out = []
    for line in text.split("\n"):
        f = line.split("\t")
        if len(f) < 27 or f[3] not in SOURCES or not re.match(r"https?://", f[4]):
            continue
        m = re.search(r"<PAGE_TITLE>(.*?)</PAGE_TITLE>", f[26])
        title = " ".join(html.unescape(m[1]).split()) if m else ""
        title = re.split(r"\s+[|–—-]\s+(?=[A-Z][^|–—]{1,30}$)", title)[0]  # drop a trailing "| Site name"
        if len(title) < 25 or not TOPICS.search(title) or NOISE.search(title):
            continue
        seen = stamp(f[1])
        p = re.search(r"<PAGE_PRECISEPUBTIMESTAMP>(\d{14})<", f[26])
        t = min(seen, stamp(p[1])) if p else seen
        if seen - t > KEEP_H * 3600:  # an old article GDELT has only just come across
            continue
        out.append(dict(ts=t, n=title[:200], u=f[4], s=SOURCES[f[3]]))
    return out


def stamp(s):
    return int(datetime.strptime(s, "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc).timestamp())


def combine(items, now_ts):
    """One list, newest first, keeping the earliest report of each story."""
    kept = []
    for i in sorted(items, key=lambda x: x["ts"]):
        if i["ts"] < now_ts - KEEP_H * 3600:
            continue
        w = words(i["n"])
        if not any(i["u"] == k["u"] or same_story(w, words(k["n"])) for k in kept):
            kept.append(i)
    return kept[::-1][:KEEP_ITEMS]


def get(name):
    with urllib.request.urlopen(BASE + name, timeout=30) as r:
        return r.read()


def update(before, now_ts):
    """New news block from the one already published. Raises when GDELT cannot be read."""
    latest = re.search(r"(\d{14})\.gkg\.csv\.zip", get("lastupdate.txt").decode())[1]
    t = datetime.strptime(latest, "%Y%m%d%H%M%S")
    items, read = list(before.get("items", [])), 0
    names = [(t - i * STEP).strftime("%Y%m%d%H%M%S") for i in range(MAX_FILES)]
    for name in names:
        if name <= before.get("through", ""):
            break
        try:
            z = zipfile.ZipFile(io.BytesIO(get(f"{name}.gkg.csv.zip")))
        except urllib.error.HTTPError as e:  # GDELT now and then skips a file
            if e.code != 404:
                raise
            continue
        items += parse(z.read(z.namelist()[0]).decode("utf-8", "replace"))
        read += 1
    if now_ts - stamp(latest) > 3 * 3600:
        raise RuntimeError(f"GDELT has published nothing since {latest} UTC")
    print(f"news: read {read} file(s) up to {latest}")
    return dict(through=latest, items=combine(items, now_ts))
