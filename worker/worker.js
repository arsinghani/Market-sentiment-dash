// Cloudflare Worker: relays fast quotes from Yahoo Finance to the dashboard with CORS.
// Free plan is plenty: the page calls it every 30 s and responses are cached for 20 s.
const SYMS = ["ES=F", "NQ=F", "^VIX", "DX-Y.NYB", "^TNX", "CL=F"];

async function quote(sym) {
  const url = `https://query1.finance.yahoo.com/v8/finance/chart/${encodeURIComponent(sym)}?interval=1m&range=1d&includePrePost=true`;
  const r = await fetch(url, { headers: { "User-Agent": "Mozilla/5.0" } });
  if (!r.ok) throw new Error(`${sym} ${r.status}`);
  const j = await r.json();
  const res = j.chart.result[0];
  // Yahoo leaves out `close` on days without trades (weekends, holidays); use the last price then.
  const closes = (res.indicators.quote[0].close || []).filter((v) => v != null);
  return { p: closes.length ? closes[closes.length - 1] : res.meta.regularMarketPrice, t: res.meta.regularMarketTime };
}

// Every 5 minutes on market days, start the monitor workflow (see monitor/RUNBOOK.md).
// GitHub's own scheduler skips most runs, so the clock lives here.
const MONITOR = "https://api.github.com/repos/arsinghani/Market-sentiment-dash/actions/workflows/monitor.yml/dispatches";

async function startMonitor(token) {
  if (!token) throw new Error("GH_DISPATCH_TOKEN secret is not set");
  const r = await fetch(MONITOR, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, Accept: "application/vnd.github+json", "User-Agent": "market-sentiment-dash" },
    body: JSON.stringify({ ref: "main", inputs: { source: "cloudflare" } }),
  });
  if (!r.ok) throw new Error(`GitHub ${r.status}: ${await r.text()}`);
}

export default {
  async scheduled(event, env, ctx) {
    await startMonitor(env.GH_DISPATCH_TOKEN);
  },
  async fetch(req, env, ctx) {
    const cors = { "Access-Control-Allow-Origin": "*", "Content-Type": "application/json", "Cache-Control": "public, max-age=20" };
    const cache = caches.default;
    const key = new Request(new URL("/q", req.url).toString());
    const hit = await cache.match(key);
    if (hit) return hit;
    // clock_secret only says whether the secret exists, so a missing one can be spotted from outside
    const out = { t: Math.floor(Date.now() / 1000), q: {}, clock_secret: Boolean(env.GH_DISPATCH_TOKEN) };
    await Promise.all(SYMS.map(async (s) => { try { out.q[s] = await quote(s); } catch (e) {} }));
    const res = new Response(JSON.stringify(out), { headers: cors });
    ctx.waitUntil(cache.put(key, res.clone()));
    return res;
  },
};
