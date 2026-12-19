// Cloudflare Worker: relays fast quotes from Yahoo Finance to the dashboard with CORS.
// Free plan is plenty: the page calls it every 30 s and responses are cached for 20 s.
const SYMS = ["ES=F", "NQ=F", "^VIX", "DX-Y.NYB", "^TNX", "CL=F"];

async function quote(sym) {
  const url = `https://query1.finance.yahoo.com/v8/finance/chart/${encodeURIComponent(sym)}?interval=1m&range=1d&includePrePost=true`;
  const r = await fetch(url, { headers: { "User-Agent": "Mozilla/5.0" } });
  if (!r.ok) throw new Error(`${sym} ${r.status}`);
  const j = await r.json();
  const res = j.chart.result[0];
  const closes = res.indicators.quote[0].close.filter((v) => v != null);
  return { p: closes.length ? closes[closes.length - 1] : res.meta.regularMarketPrice, t: res.meta.regularMarketTime };
}

export default {
  async fetch(req, env, ctx) {
    const cors = { "Access-Control-Allow-Origin": "*", "Content-Type": "application/json", "Cache-Control": "public, max-age=20" };
    const cache = caches.default;
    const key = new Request(new URL("/q", req.url).toString());
    const hit = await cache.match(key);
    if (hit) return hit;
    const out = { t: Math.floor(Date.now() / 1000), q: {} };
    await Promise.all(SYMS.map(async (s) => { try { out.q[s] = await quote(s); } catch (e) {} }));
    const res = new Response(JSON.stringify(out), { headers: cors });
    ctx.waitUntil(cache.put(key, res.clone()));
    return res;
  },
};
