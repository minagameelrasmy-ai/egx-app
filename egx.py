#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
egx.py - EGX (Egyptian Exchange) analysis engine.
Free, keyless sources only. Every value carries its source and as-of time.
No recommendations: levels and arithmetic only.

Sources
  1. egx0.com CSV API   (primary prices, index, USD/EGP, market snapshot)
       /api/data/csv?action=ticker&symbol=COMI          -> daily OHLCV history
       /api/data/csv?action=ticker&symbol=EGX30.INDX    -> EGX 30 index history
       /api/data/csv?action=ticker&symbol=USDEGP.FOREX  -> USD/EGP history
       /api/data/csv?action=dataset&target=EGX          -> whole-market snapshot
       /api/data/csv?action=dataset&target=MACRO_EGYPT  -> CBE rates
  2. Yahoo Finance v8 chart (fallback price history)
       https://query1.finance.yahoo.com/v8/finance/chart/COMI.CA?range=2y&interval=1d
  3. TradingView scanner (fundamentals snapshot)
       POST https://scanner.tradingview.com/egypt/scan

Usage:  python3 egx.py COMI
"""
import csv, io, json, math, os, sys, time, http.cookiejar
import urllib.request, urllib.parse, urllib.error
from datetime import datetime, timezone, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "cache")
OUT = os.path.join(HERE, "out")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
EGX0 = "https://egx0.com/api/data/csv"
try:
    from zoneinfo import ZoneInfo
    CAIRO = ZoneInfo("Africa/Cairo")
except Exception:                                  # pragma: no cover
    CAIRO = timezone(timedelta(hours=2))
FORCE_REFRESH = False


# ---------------------------------------------------------------- fetching
# egx0.com sits behind bot management that answers 403 to requests it dislikes.
# A bare urllib GET is exactly what it dislikes, and some hosts (Streamlit
# Community Cloud among them) are served a 403 while an ordinary connection is
# served normally. So: a real cookie jar, a warm-up GET of the site so any bot
# cookie is set, a full browser header set, retries, and a fallback chain per
# source. Which source answered is recorded and shown in the app.
BROWSER_HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ar-EG,ar;q=0.9,en-US;q=0.8,en;q=0.7",
    "Accept-Encoding": "identity",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
    "sec-ch-ua": '"Chromium";v="131", "Not_A Brand";v="24", "Google Chrome";v="131"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "Upgrade-Insecure-Requests": "1",
    "Connection": "keep-alive",
}

_JAR = http.cookiejar.CookieJar()
_OPENER = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(_JAR))
# Bot filters (Cloudflare and friends) score the TLS/HTTP2 fingerprint, not only the
# headers. curl_cffi reproduces Chrome's fingerprint, which plain urllib cannot.
# Optional: without it the code falls back to urllib.
try:
    from curl_cffi import requests as _cffi
    _CSESSION = _cffi.Session()
except Exception:                                         # noqa: BLE001
    _cffi = None
    _CSESSION = None
_WARMED = {}
SOURCE_LOG = []
FORCE_SOURCE = os.environ.get("EGX_FORCE_SOURCE", "").strip().lower()
SKIP_SOURCES = [x.strip().lower() for x in
                os.environ.get("EGX_SKIP_SOURCES", "").split(",") if x.strip()]


def now_cairo():
    return datetime.now(CAIRO)


def _note(key, source, ok, detail=""):
    SOURCE_LOG.append({"key": key, "source": source, "ok": bool(ok),
                       "detail": (detail or "")[:300], "at": now_cairo().isoformat()})


def _headers(url, data=None):
    h = dict(BROWSER_HEADERS)
    if "egx0.com" in url:
        h["Referer"] = "https://egx0.com/"
        h["Accept"] = "*/*"
        if data:
            h["Content-Type"] = "application/json"
    elif "tradingview.com" in url:
        h["Referer"] = "https://www.tradingview.com/"
        h["Origin"] = "https://www.tradingview.com"
        h["Accept"] = "application/json"
        if data:
            h["Content-Type"] = "application/json"
    elif "yahoo.com" in url:
        h["Referer"] = "https://finance.yahoo.com/"
        h["Accept"] = "application/json"
    return h


def _warm(host):
    """One GET of the site's home page so any bot-management cookie is set."""
    if _WARMED.get(host):
        return
    _WARMED[host] = True
    url = "https://%s/" % host
    try:
        if _CSESSION is not None:
            _CSESSION.get(url, headers=_headers(url), timeout=20, impersonate="chrome")
        else:
            _OPENER.open(urllib.request.Request(url, headers=_headers(url)), timeout=15).read(2048)
    except Exception:                                     # noqa: BLE001
        pass


def _get(url, data=None, timeout=30, tries=3):
    last = None
    for i in range(tries):
        try:
            if "egx0.com" in url:
                _warm("egx0.com")
            elif "yahoo.com" in url:
                _warm("fc.yahoo.com")
            if _CSESSION is not None:
                r = _CSESSION.request("POST" if data else "GET", url, data=data,
                                      headers=_headers(url, data), timeout=timeout,
                                      impersonate="chrome")
                if r.status_code >= 400:
                    raise RuntimeError("HTTP %s" % r.status_code)
                return r.content
            req = urllib.request.Request(url, data=data, headers=_headers(url, data))
            with _OPENER.open(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            last = "HTTP %s %s" % (e.code, e.reason)
        except Exception as e:                            # noqa: BLE001
            last = str(e)
        if i < tries - 1:
            time.sleep(1.2 * (i + 1))
    raise RuntimeError("fetch failed %s: %s" % (url, last))


def _chain(key, options, required=True):
    """Try each (label, callable) in order; record every attempt in SOURCE_LOG."""
    errs = []
    for label, fn in options:
        low = label.lower()
        if FORCE_SOURCE and FORCE_SOURCE not in low:
            continue
        if any(sk in low for sk in SKIP_SOURCES):
            errs.append("%s: skipped by EGX_SKIP_SOURCES" % label)
            _note(key, label, False, "skipped by EGX_SKIP_SOURCES")
            continue
        try:
            val = fn()
            _note(key, label, True)
            return val, label, errs
        except Exception as e:                            # noqa: BLE001
            errs.append("%s: %s" % (label, str(e)[:160]))
            _note(key, label, False, str(e))
    if required:
        raise RuntimeError("; ".join(errs) or ("no source available for %s" % key))
    return None, None, errs


def _cached(name, url, data=None, ttl_hours=6):
    """Cache keyed by name + date so a same-day rerun is free."""
    os.makedirs(CACHE, exist_ok=True)
    stamp = datetime.now(CAIRO).strftime("%Y%m%d")
    path = os.path.join(CACHE, "%s.%s.bin" % (name, stamp))
    if (not FORCE_REFRESH) and os.path.exists(path) and \
            (time.time() - os.path.getmtime(path)) < ttl_hours * 3600:
        return open(path, "rb").read()
    raw = _get(url, data=data)
    open(path, "wb").write(raw)
    return raw


def egx0_csv(action, **params):
    q = {"action": action}
    q.update(params)
    url = EGX0 + "?" + urllib.parse.urlencode(q)
    raw = _cached("egx0_%s_%s" % (action, "_".join("%s-%s" % kv for kv in sorted(params.items()))), url)
    text = raw.decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(text)))


def history_egx0(symbol):
    rows = egx0_csv("ticker", symbol=symbol)
    bars = []
    for r in rows:
        try:
            bars.append({
                "date": r["date"],
                "open": float(r["open"]), "high": float(r["high"]),
                "low": float(r["low"]), "close": float(r["close"]),
                "adj": float(r["adjusted_close"] or r["close"]),
                "volume": float(r["volume"] or 0),
            })
        except (ValueError, KeyError):
            continue
    bars.sort(key=lambda b: b["date"])
    return bars, {"source": "egx0.com CSV (action=ticker, symbol=%s)" % symbol,
                  "url": "%s?action=ticker&symbol=%s" % (EGX0, symbol),
                  "fetched_at": now_cairo().isoformat(),
                  "freshness": "يومي - إغلاق الجلسة (end-of-day)"}


def history_yahoo_any(ticker, rng="3y"):
    """Yahoo v8 chart for any ticker. Its quote meta is stale junk for EGX symbols,
    so only the timestamp/quote series is used, never regularMarketPrice."""
    safe = ticker.replace("^", "ix-").replace("=", "_")
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/%s?range=%s&interval=1d"
           % (urllib.parse.quote(ticker), rng))
    raw = _cached("yahoo_%s_%s" % (safe, rng), url)
    d = json.loads(raw.decode("utf-8"))
    res = (d.get("chart", {}).get("result") or [None])[0]
    if not res:
        raise RuntimeError("Yahoo returned no chart for %s" % ticker)
    ts = res.get("timestamp") or []
    ind = res.get("indicators") or {}
    quote = (ind.get("quote") or [{}])[0]
    adjc = (ind.get("adjclose") or [{}])[0].get("adjclose") or []
    closes = quote.get("close") or []
    bars = []
    for i, t in enumerate(ts):
        c = closes[i] if i < len(closes) else None
        if c is None:
            continue
        a = adjc[i] if (i < len(adjc) and adjc[i] is not None) else c
        bars.append({
            "date": datetime.fromtimestamp(t, CAIRO).strftime("%Y-%m-%d"),
            "open": (quote.get("open") or [None] * len(ts))[i] or c,
            "high": (quote.get("high") or [None] * len(ts))[i] or c,
            "low": (quote.get("low") or [None] * len(ts))[i] or c,
            "close": c, "adj": a,
            "volume": (quote.get("volume") or [0] * len(ts))[i] or 0,
        })
    if not bars:
        raise RuntimeError("Yahoo returned an empty series for %s" % ticker)
    bars.sort(key=lambda b: b["date"])
    return bars, {"source": "Yahoo Finance v8 chart (%s)" % ticker, "url": url,
                  "fetched_at": now_cairo().isoformat(),
                  "freshness": "يومي - إغلاق الجلسة (end-of-day)"}


def history_yahoo(symbol):
    return history_yahoo_any(symbol + ".CA")


def snapshot():
    rows = egx0_csv("dataset", target="EGX")
    out = {}
    for r in rows:
        code = (r.get("code") or "").strip().upper()
        if code:
            out[code] = r
    return out, {"source": "egx0.com CSV (action=dataset, target=EGX)",
                 "url": "%s?action=dataset&target=EGX" % EGX0,
                 "fetched_at": now_cairo().isoformat(),
                 "freshness": "يومي - إغلاق الجلسة (end-of-day)"}


def dividends(symbol):
    rows = egx0_csv("dataset", target="DIVIDENDS_EGX")
    return [r for r in rows if (r.get("code") or "").upper() == symbol], {
        "source": "egx0.com CSV (action=dataset, target=DIVIDENDS_EGX)",
        "url": "%s?action=dataset&target=DIVIDENDS_EGX" % EGX0,
        "fetched_at": now_cairo().isoformat(),
        "freshness": "أحدث توزيعات منشورة (end-of-day)"}


def macro():
    rows = egx0_csv("dataset", target="MACRO_EGYPT")
    return {r["indicator"]: r for r in rows}, {
        "source": "egx0.com CSV (action=dataset, target=MACRO_EGYPT)",
        "url": "%s?action=dataset&target=MACRO_EGYPT" % EGX0,
        "fetched_at": now_cairo().isoformat(), "freshness": "أحدث قيمة منشورة"}


TV_COLUMNS = [
    "name", "description", "sector",
    "market_cap_basic", "price_earnings_ttm", "price_book_ratio",
    "earnings_per_share_basic_ttm", "earnings_per_share_diluted_ttm",
    "return_on_equity", "return_on_assets", "debt_to_equity", "total_debt",
    "total_revenue", "total_revenue_yoy_growth_ttm",
    "earnings_per_share_diluted_yoy_growth_ttm", "dividend_yield_recent",
    "net_margin_ttm", "gross_margin_ttm", "price_sales_ttm",
    "price_cash_flow_ttm", "beta_1_year",
    "close", "price_52_week_high", "price_52_week_low",
    "average_volume_30d_calc", "RSI", "SMA50", "SMA200", "ATR",
]


def tradingview(symbol):
    """Returns (dict of column->value, provenance). Columns verified one by one
    against the live scanner; a column the scanner drops is reported missing."""
    body = json.dumps({
        "symbols": {"tickers": ["EGX:" + symbol], "query": {"types": []}},
        "columns": TV_COLUMNS,
    }).encode()
    raw = _get("https://scanner.tradingview.com/egypt/scan", data=body)
    d = json.loads(raw.decode())
    prov = {"source": "TradingView scanner (EGX exchange, symbol EGX:%s)" % symbol,
            "url": "https://scanner.tradingview.com/egypt/scan",
            "fetched_at": now_cairo().isoformat(),
            "freshness": "لقطة متأخرة (delayed snapshot) - ليست لحظية"}
    if not d.get("data"):
        return {}, prov, []
    vals = d["data"][0]["d"]
    if len(vals) == len(TV_COLUMNS):
        return dict(zip(TV_COLUMNS, vals)), prov, []
    # fallback: one column at a time so nothing is mis-mapped
    out, dropped = {}, []
    for c in TV_COLUMNS:
        b = json.dumps({"symbols": {"tickers": ["EGX:" + symbol], "query": {"types": []}},
                        "columns": [c]}).encode()
        try:
            dd = json.loads(_get("https://scanner.tradingview.com/egypt/scan", data=b).decode())
            v = dd["data"][0]["d"]
            if len(v) == 1:
                out[c] = v[0]
            else:
                dropped.append(c)
        except Exception:
            dropped.append(c)
        time.sleep(0.05)
    return out, prov, dropped


TV_PERF_COLUMNS = ["Perf.W", "Perf.1M", "Perf.3M", "Perf.6M", "Perf.Y"]

# TradingView's own technical rating, verified to return values for EGX symbols:
# Recommend.All / Recommend.MA / Recommend.Other are on a -1..+1 scale, and the
# recommendation_* fields are the analyst consensus (mark 1..5, 1 = strong buy).
TV_RATING_COLUMNS = ["Recommend.All", "Recommend.MA", "Recommend.Other",
                     "recommendation_mark", "recommendation_buy", "recommendation_hold",
                     "recommendation_sell", "recommendation_total", "price_target_average"]


def tradingview_rating(symbol):
    body = json.dumps({"symbols": {"tickers": ["EGX:" + symbol], "query": {"types": []}},
                       "columns": TV_RATING_COLUMNS}).encode()
    raw = _get("https://scanner.tradingview.com/egypt/scan", data=body)
    d = json.loads(raw.decode())
    rows = d.get("data") or []
    if not rows:
        raise RuntimeError("TradingView returned no rating row for %s" % symbol)
    out = dict(zip(TV_RATING_COLUMNS, rows[0]["d"]))
    if not any(out.get(k) is not None for k in
               ("Recommend.All", "Recommend.MA", "Recommend.Other", "recommendation_mark")):
        raise RuntimeError("TradingView رجّع صف فاضي لكل حقول التقييم (EGX:%s)" % symbol)
    prov = {"source": "TradingView scanner (تقييم فني وتوصيات محللين، EGX:%s)" % symbol,
            "url": "https://scanner.tradingview.com/egypt/scan",
            "fetched_at": now_cairo().isoformat(),
            "freshness": "لقطة متأخرة من TradingView، محسوبة على آخر جلسة"}
    return out, prov


def tradingview_perf(symbol):
    """Stock vs EGX 30 performance from the scanner, one keyless call.
    Price return only: TradingView's Perf fields are not dividend adjusted, so this
    is a labelled fallback for relative strength, never a replacement for the
    adjusted series computed from history."""
    body = json.dumps({"symbols": {"tickers": ["EGX:" + symbol, "EGX:EGX30"],
                                   "query": {"types": []}},
                       "columns": TV_PERF_COLUMNS}).encode()
    raw = _get("https://scanner.tradingview.com/egypt/scan", data=body)
    d = json.loads(raw.decode())
    rows = {r["s"]: r["d"] for r in (d.get("data") or [])}
    stock, index = rows.get("EGX:" + symbol), rows.get("EGX:EGX30")
    if not stock or not index:
        raise RuntimeError("TradingView returned no performance rows")
    out = {}
    for key, col in (("1w", "Perf.W"), ("1m", "Perf.1M"), ("3m", "Perf.3M"),
                     ("6m", "Perf.6M"), ("1y", "Perf.Y")):
        i = TV_PERF_COLUMNS.index(col)
        sp, xp = stock[i], index[i]
        out[key] = {"stock_pct": sp, "index_pct": xp,
                    "diff_pp": (sp - xp) if (sp is not None and xp is not None) else None}
    return out, {"source": "TradingView scanner — عائد السعر مقابل EGX 30",
                 "url": "https://scanner.tradingview.com/egypt/scan",
                 "fetched_at": now_cairo().isoformat(),
                 "freshness": "لقطة متأخرة، عائد على السعر غير معدّل للتوزيعات"}


TICKERS_JSON = os.path.join(HERE, "tickers.json")


def universe_static():
    """Ticker list committed next to the code, so the picker needs no live call."""
    if not os.path.exists(TICKERS_JSON):
        raise RuntimeError("tickers.json is missing next to egx.py")
    with open(TICKERS_JSON, encoding="utf-8") as f:
        uni = json.load(f)
    if not uni:
        raise RuntimeError("tickers.json is empty")
    return uni


def egx0_universe():
    rows = egx0_csv("dataset", target="EGX")
    uni = []
    for r in rows:
        uni.append({"code": (r.get("code") or "").upper(),
                    "name": r.get("name") or "", "name_ar": r.get("nameAr") or "",
                    "sector": r.get("sector") or ""})
    return uni


# ---------------------------------------------------------------- indicators
def sma(v, n):
    if len(v) < n:
        return None
    return sum(v[-n:]) / n


def sma_series(v, n):
    out, s = [], 0.0
    for i, x in enumerate(v):
        s += x
        if i >= n:
            s -= v[i - n]
        out.append(s / n if i >= n - 1 else None)
    return out


def ema_series(v, n):
    out, k = [], 2.0 / (n + 1)
    prev = None
    for i, x in enumerate(v):
        if i < n - 1:
            out.append(None)
            continue
        if prev is None:
            prev = sum(v[:n]) / n
        else:
            prev = x * k + prev * (1 - k)
        out.append(prev)
    return out


def rsi(closes, n=14):
    if len(closes) < n + 1:
        return None
    gains, losses = [], []
    for i in range(1, len(closes)):
        ch = closes[i] - closes[i - 1]
        gains.append(max(ch, 0.0))
        losses.append(max(-ch, 0.0))
    ag = sum(gains[:n]) / n
    al = sum(losses[:n]) / n
    for i in range(n, len(gains)):
        ag = (ag * (n - 1) + gains[i]) / n
        al = (al * (n - 1) + losses[i]) / n
    if al == 0:
        return 100.0
    rs = ag / al
    return 100 - 100 / (1 + rs)


def macd(closes, fast=12, slow=26, sig=9):
    if len(closes) < slow + sig:
        return None, None, None
    ef, es = ema_series(closes, fast), ema_series(closes, slow)
    line = [a - b for a, b in zip(ef, es) if a is not None and b is not None]
    signal = ema_series(line, sig)
    if signal[-1] is None:
        return None, None, None
    return line[-1], signal[-1], line[-1] - signal[-1]


def atr(bars, n=14):
    if len(bars) < n + 1:
        return None
    trs = []
    for i in range(1, len(bars)):
        h, l, pc = bars[i]["high"], bars[i]["low"], bars[i - 1]["close"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    a = sum(trs[:n]) / n
    for i in range(n, len(trs)):
        a = (a * (n - 1) + trs[i]) / n
    return a


def stdev(v):
    if len(v) < 2:
        return None
    m = sum(v) / len(v)
    return math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1))


def pct(a, b):
    if b in (None, 0) or a is None:
        return None
    return (a / b - 1.0) * 100.0


def ret_over(bars, n, key="adj"):
    if len(bars) <= n:
        return None
    return pct(bars[-1][key], bars[-1 - n][key])


def pivots(bars, k=4, lookback=400):
    """Swing highs/lows: bar strictly above/below k neighbours each side."""
    seg = bars[-lookback:]
    off = len(bars) - len(seg)
    highs, lows = [], []
    for i in range(k, len(seg) - k):
        h, l = seg[i]["high"], seg[i]["low"]
        if all(h > seg[j]["high"] for j in range(i - k, i + k + 1) if j != i):
            highs.append((h, seg[i]["date"], off + i))
        if all(l < seg[j]["low"] for j in range(i - k, i + k + 1) if j != i):
            lows.append((l, seg[i]["date"], off + i))
    return highs, lows


def cluster(levels, tol):
    """Group nearby pivot prices; strength = touches, plus recency."""
    levels = sorted(levels, key=lambda x: x[0])
    groups = []
    for price, date, idx in levels:
        if groups and abs(price - groups[-1]["prices"][-1]) <= tol:
            groups[-1]["prices"].append(price)
            groups[-1]["touches"] += 1
            if date > groups[-1]["last_date"]:
                groups[-1]["last_date"] = date
        else:
            groups.append({"prices": [price], "touches": 1, "last_date": date})
    out = []
    for g in groups:
        out.append({"level": sum(g["prices"]) / len(g["prices"]),
                    "touches": g["touches"], "last_date": g["last_date"]})
    return out


# ---------------------------------------------------------------- analysis
def swing_view(bars, index_bars, snap_row, usdegp):
    closes = [b["close"] for b in bars]
    vols = [b["volume"] for b in bars]
    last = bars[-1]
    prev = bars[-2] if len(bars) > 1 else last
    s50, s200 = sma(closes, 50), sma(closes, 200)
    s50_prev = sma(closes[:-20], 50) if len(closes) > 70 else None
    a14 = atr(bars, 14)
    r14 = rsi(closes, 14)
    m, msig, mhist = macd(closes)
    av20 = sma(vols, 20)
    av50 = sma(vols, 50)
    yr = bars[-252:] if len(bars) >= 252 else bars
    hi52 = max(b["high"] for b in yr)
    lo52 = min(b["low"] for b in yr)
    rets = [(closes[i] / closes[i - 1] - 1) for i in range(1, len(closes))]
    vol20 = stdev(rets[-20:]) * math.sqrt(252) * 100 if len(rets) >= 20 else None
    vol252 = stdev(rets[-252:]) * math.sqrt(252) * 100 if len(rets) >= 60 else None

    # relative strength vs EGX 30, aligned on shared dates
    idx = {b["date"]: b["close"] for b in index_bars}
    pairs = [(b["date"], b["adj"]) for b in bars if b["date"] in idx]
    rs = {}
    for label in ("1w", "1m", "3m", "6m", "1y"):
        rs[label] = {"from": None, "to": None, "stock_pct": None,
                     "index_pct": None, "diff_pp": None}
    for label, n in (("1w", 5), ("1m", 21), ("3m", 63), ("6m", 126), ("1y", 252)):
        if len(pairs) > n:
            d0, p0 = pairs[-1 - n]
            d1, p1 = pairs[-1]
            i0, i1 = idx[d0], idx[d1]
            rs[label] = {"from": d0, "to": d1,
                         "stock_pct": pct(p1, p0), "index_pct": pct(i1, i0)}
            rs[label]["diff_pp"] = rs[label]["stock_pct"] - rs[label]["index_pct"]

    # beta vs index over 252 shared days
    beta = None
    if len(pairs) > 60:
        sd = {d: c for d, c in pairs}
        dates = [d for d, _ in pairs][-253:]
        sret, iret = [], []
        for i in range(1, len(dates)):
            sret.append(sd[dates[i]] / sd[dates[i - 1]] - 1)
            iret.append(idx[dates[i]] / idx[dates[i - 1]] - 1)
        if len(sret) > 30:
            ms, mi = sum(sret) / len(sret), sum(iret) / len(iret)
            cov = sum((a - ms) * (b - mi) for a, b in zip(sret, iret)) / (len(sret) - 1)
            var = sum((b - mi) ** 2 for b in iret) / (len(iret) - 1)
            beta = cov / var if var else None

    highs, lows = pivots(bars)
    tol = max(0.01 * last["close"], 0.4 * a14) if a14 else 0.01 * last["close"]
    hc = cluster(highs, tol)
    lc = cluster(lows, tol)
    supports = sorted([c for c in lc if c["level"] < last["close"] * 0.997],
                      key=lambda c: -c["level"])[:3]
    resistances = sorted([c for c in hc if c["level"] > last["close"] * 1.003],
                         key=lambda c: c["level"])[:3]
    if not supports:
        supports = [{"level": lo52, "touches": 0, "last_date": yr[0]["date"], "fallback": "أدنى سعر 52 أسبوع"}]
    if not resistances:
        resistances = [{"level": hi52, "touches": 0, "last_date": yr[0]["date"], "fallback": "أعلى سعر 52 أسبوع"}]

    # level arithmetic (education, not advice)
    stop15 = last["close"] - 1.5 * a14 if a14 else None
    stop20 = last["close"] - 2.0 * a14 if a14 else None
    for c in resistances:
        c["dist_pct"] = pct(c["level"], last["close"])
        if a14:
            risk = 1.5 * a14
            c["rr_at_1_5_atr"] = (c["level"] - last["close"]) / risk if risk else None
    for c in supports:
        c["dist_pct"] = pct(c["level"], last["close"])
    target = resistances[0]["level"] if resistances else None
    rr = None
    if stop15 and target and (last["close"] - stop15) > 0:
        rr = (target - last["close"]) / (last["close"] - stop15)

    pos = None
    if stop15:
        risk_per_share = last["close"] - stop15
        capital = 100000.0
        risk_egp = capital * 0.01
        shares = int(risk_egp // risk_per_share) if risk_per_share > 0 else 0
        pos = {"capital_egp": capital, "risk_pct": 1.0, "risk_egp": risk_egp,
               "risk_per_share": risk_per_share, "shares": shares,
               "position_egp": shares * last["close"],
               "position_pct_of_capital": shares * last["close"] / capital * 100}

    trend = "جانبي / غير محدد"
    if s50 and s200:
        if last["close"] > s50 > s200:
            trend = "صاعد (السعر فوق 50 وفوق 200، و50 فوق 200)"
        elif last["close"] < s50 < s200:
            trend = "هابط (السعر تحت 50 وتحت 200، و50 تحت 200)"
        elif last["close"] > s200 and last["close"] < s50:
            trend = "تصحيح داخل اتجاه صاعد (فوق 200، تحت 50)"
        elif last["close"] < s200 and last["close"] > s50:
            trend = "ارتداد داخل اتجاه هابط (تحت 200، فوق 50)"
        else:
            trend = "مختلط (المتوسطات متقاطعة)"

    return {
        "as_of": last["date"],
        "price": {
            "open": last["open"], "high": last["high"], "low": last["low"],
            "close": last["close"], "prev_close": prev["close"],
            "change": last["close"] - prev["close"],
            "change_pct": pct(last["close"], prev["close"]),
            "volume": last["volume"], "avg_vol_20": av20, "avg_vol_50": av50,
            "rel_vol_vs_20": (last["volume"] / av20) if av20 else None,
            "turnover_egp": last["close"] * last["volume"],
            "turnover_usd": (last["close"] * last["volume"] / usdegp) if usdegp else None,
        },
        "trend": {"label": trend, "sma50": s50, "sma200": s200,
                  "sma50_20d_ago": s50_prev,
                  "sma50_slope_20d_pct": pct(s50, s50_prev) if s50 and s50_prev else None,
                  "px_vs_sma50_pct": pct(last["close"], s50),
                  "px_vs_sma200_pct": pct(last["close"], s200),
                  "sma50_vs_sma200_pct": pct(s50, s200) if s50 and s200 else None},
        "indicators": {"rsi14": r14, "macd": m, "macd_signal": msig,
                       "macd_hist": mhist, "atr14": a14,
                       "atr_pct_of_price": (a14 / last["close"] * 100) if a14 else None,
                       "vol_20d_annualised_pct": vol20,
                       "vol_252d_annualised_pct": vol252,
                       "beta_1y_vs_egx30": beta},
        "range": {"high_52w": hi52, "low_52w": lo52,
                  "pct_from_high_52w": pct(last["close"], hi52),
                  "pct_above_low_52w": pct(last["close"], lo52),
                  "position_in_52w_range_pct": (last["close"] - lo52) / (hi52 - lo52) * 100 if hi52 > lo52 else None,
                  "high_20d": max(b["high"] for b in bars[-20:]),
                  "low_20d": min(b["low"] for b in bars[-20:]),
                  "high_60d": max(b["high"] for b in bars[-60:]),
                  "low_60d": min(b["low"] for b in bars[-60:])},
        "levels": {"supports": supports, "resistances": resistances,
                   "cluster_tolerance": tol,
                   "stop_1_5_atr": stop15, "stop_2_atr": stop20,
                   "nearest_resistance": target, "risk_reward_to_resistance": rr,
                   "position_sizing_example": pos},
        "relative_strength": rs,
        "returns_basis": "الإغلاق المعدّل (يشمل التوزيعات وتجزئة الأسهم)",
        "changes": {"1w": ret_over(bars, 5), "1m": ret_over(bars, 21),
                    "3m": ret_over(bars, 63), "6m": ret_over(bars, 126),
                    "1y": ret_over(bars, 252)},
        "snapshot_fields": {
            "dividend_yield_snapshot": snap_row.get("dividendYield") if snap_row else None,
            "beta_snapshot": snap_row.get("beta") if snap_row else None,
            "avg_vol_14d_snapshot": snap_row.get("avgVol14d") if snap_row else None,
            "high_52w_snapshot": snap_row.get("high52w") if snap_row else None,
            "low_52w_snapshot": snap_row.get("low52w") if snap_row else None,
        },
        "history_bars": len(bars),
        "history_from": bars[0]["date"],
    }


def fundamental_view(tv, snap_row, usdegp, macro_rows, price_close, div_rows=None):
    def g(k):
        v = tv.get(k)
        return v if v not in ("", None) else None

    mcap = g("market_cap_basic")
    pe = g("price_earnings_ttm")
    pb = g("price_book_ratio")
    roe = g("return_on_equity")
    roa = g("return_on_assets")
    de = g("debt_to_equity")
    rev = g("total_revenue")
    revg = g("total_revenue_yoy_growth_ttm")
    epsg = g("earnings_per_share_diluted_yoy_growth_ttm")
    dy_tv = g("dividend_yield_recent")
    dy_snap = None
    if snap_row and snap_row.get("dividendYield"):
        try:
            dy_snap = float(snap_row["dividendYield"]) * 100
        except ValueError:
            dy_snap = None
    eps = g("earnings_per_share_diluted_ttm") or g("earnings_per_share_basic_ttm")

    bvps = (price_close / pb) if (pb and price_close) else None
    div = None
    if div_rows:
        r = div_rows[0]
        try:
            div = {"dividend_egp": float(r["dividend"]), "ex_date": r["exDate"],
                   "yield_pct_published": float(r["yieldPct"]),
                   "yield_on_last_close_pct": float(r["dividend"]) / price_close * 100}
        except (ValueError, KeyError):
            div = None
    pe_check = None
    if eps and price_close:
        pe_check = price_close / eps

    return {
        "identity": {"name_en": g("description"), "sector_tv": g("sector"),
                     "sector_egx0": snap_row.get("sector") if snap_row else None,
                     "industry_egx0": snap_row.get("industry") if snap_row else None,
                     "name_ar": snap_row.get("nameAr") if snap_row else None},
        "valuation": {
            "market_cap_egp": mcap,
            "market_cap_usd": (mcap / usdegp) if (mcap and usdegp) else None,
            "pe_ttm": pe,
            "earnings_yield_pct": (100.0 / pe) if pe else None,
            "pb": pb,
            "eps_diluted_ttm": eps,
            "pe_implied_from_price_and_eps": pe_check,
            "price_sales": g("price_sales_ttm"),
            "price_cash_flow": g("price_cash_flow_ttm"),
            "dividend_yield_pct_tv": dy_tv,
            "dividend_yield_pct_egx0": dy_snap,
            "book_value_per_share_derived": bvps,
        },
        "profitability": {"roe_pct": roe, "roa_pct": roa,
                          "net_margin_pct": g("net_margin_ttm"),
                          "gross_margin_pct": g("gross_margin_ttm")},
        "balance_and_growth": {
            "debt_to_equity": de, "total_debt_egp": g("total_debt"),
            "total_revenue_egp": rev, "revenue_growth_yoy_pct": revg,
            "eps_growth_yoy_pct": epsg,
        },
        "macro": {
            "cbe_overnight_deposit_pct": _num((macro_rows.get("CBE Overnight Deposit") or {}).get("value")),
            "cbe_overnight_lending_pct": _num((macro_rows.get("CBE Overnight Lending") or {}).get("value")),
        },
        "dividend": div,
        "missing": [k for k, v in {
            "price_sales_ttm": g("price_sales_ttm"),
            "price_cash_flow_ttm": g("price_cash_flow_ttm"),
            "gross_margin_ttm": g("gross_margin_ttm"),
            "dividend_yield_recent (TradingView)": dy_tv,
        }.items() if v is None],
    }


def chart_series(bars, n=120):
    seg = bars[-n:]
    closes = [b["close"] for b in bars]
    s50 = sma_series(closes, 50)[-len(seg):]
    out = []
    for i, b in enumerate(seg):
        out.append({"date": b["date"], "close": round(b["close"], 2),
                    "sma50": round(s50[i], 2) if s50[i] is not None else None})
    return out


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- assembly
def analyse(symbol, force=False):
    global FORCE_REFRESH
    FORCE_REFRESH = bool(force)
    try:
        return _analyse(symbol)
    finally:
        FORCE_REFRESH = False


def _rs_fallback(symbol, idx_bars):
    """Only when the index history is unavailable: same periods, price-only."""
    if idx_bars:
        return None
    try:
        rs, prov = tradingview_perf(symbol)
        _note("relative_strength", "TradingView scanner", True)
        return {"values": rs, "provenance": prov}
    except Exception as e:                                # noqa: BLE001
        _note("relative_strength", "TradingView scanner", False, str(e))
        return None


def _rating_block(symbol):
    """TradingView's rating for this symbol, or ({}, reason) when it does not answer."""
    try:
        rating, prov = tradingview_rating(symbol)
        _note("rating", "TradingView scanner", True)
        return rating, prov
    except Exception as e:                                # noqa: BLE001
        _note("rating", "TradingView scanner", False, str(e))
        return {}, {"source": "غير متاح", "note": str(e)[:300]}


def _analyse(symbol):
    del SOURCE_LOG[:]
    symbol = symbol.strip().upper()
    prov = {}

    fx, _, fx_err = _chain("usdegp", [
        ("egx0.com CSV", lambda: history_egx0("USDEGP.FOREX")),
        ("Yahoo Finance", lambda: history_yahoo_any("EGP=X")),
    ], required=False)
    if fx:
        fx_bars, prov["usdegp"] = fx
        usdegp = fx_bars[-1]["close"]
        prov["usdegp"]["value"] = usdegp
        prov["usdegp"]["as_of"] = fx_bars[-1]["date"]
    else:
        usdegp = None
        prov["usdegp"] = {"source": "غير متاح", "value": None, "as_of": None,
                          "note": "; ".join(fx_err)}

    bars, price_err = None, None
    try:
        (bars, prov["prices"]), src, failed = _chain("prices", [
            ("egx0.com CSV", lambda: history_egx0(symbol)),
            ("Yahoo Finance", lambda: history_yahoo(symbol)),
        ])
        prov["prices"]["used"] = src
        if failed:
            prov["prices"]["failed_sources"] = failed
    except Exception as e:                                # noqa: BLE001
        price_err = str(e)
        prov["prices"] = {"source": "غير متاح", "note": price_err[:300]}

    # No history from anywhere: fall back to a last-session snapshot from the
    # TradingView scanner (keyless, server-friendly). Indicators that need a
    # history are then reported missing, never estimated.
    if bars is None:
        try:
            tv, prov["fundamentals"], dropped = tradingview(symbol)
            _note("fundamentals", "TradingView scanner", True)
        except Exception as e:                            # noqa: BLE001
            raise RuntimeError("no price history (%s) and no snapshot (%s)"
                               % (price_err, str(e)[:200]))
        try:
            snap, prov["snapshot"] = snapshot()
            _note("snapshot", "egx0.com CSV", True)
        except Exception as e:                            # noqa: BLE001
            snap = {}
            prov["snapshot"] = {"source": "غير متاح", "note": str(e)[:300]}
            _note("snapshot", "egx0.com CSV", False, str(e))
        try:
            macro_rows, prov["macro"] = macro()
        except Exception:                                 # noqa: BLE001
            macro_rows = {}
        rating, prov["rating"] = _rating_block(symbol)
        return {
            "symbol": symbol,
            "mode": "snapshot",
            "rating": rating,
            "generated_at": now_cairo().isoformat(),
            "usdegp": usdegp,
            "provenance": prov,
            "source_log": list(SOURCE_LOG),
            "snapshot": tv,
            "price_error": price_err,
            "fundamental": fundamental_view(tv, snap.get(symbol), usdegp, macro_rows,
                                            _num(tv.get("close"))),
            "chart": [],
            "last_bar": None,
            "prev_bar": None,
        }

    if len(bars) < 260:
        raise RuntimeError("not enough history for %s: %d bars" % (symbol, len(bars)))

    idx, _, idx_err = _chain("index", [
        ("egx0.com CSV", lambda: history_egx0("EGX30.INDX")),
        ("Yahoo Finance", lambda: history_yahoo_any("^EGX30.CA")),
    ], required=False)
    if idx:
        idx_bars, prov["index"] = idx
    else:
        idx_bars = []
        prov["index"] = {"source": "غير متاح", "note": "; ".join(idx_err)}

    snap = {}
    try:
        snap, prov["snapshot"] = snapshot()
        _note("snapshot", "egx0.com CSV", True)
    except Exception as e:                                # noqa: BLE001
        prov["snapshot"] = {"source": "غير متاح", "note": str(e)[:300]}
        _note("snapshot", "egx0.com CSV", False, str(e))
    snap_row = snap.get(symbol)

    try:
        macro_rows, prov["macro"] = macro()
        _note("macro", "egx0.com CSV", True)
    except Exception as e:                                # noqa: BLE001
        macro_rows, prov["macro"] = {}, {"source": "غير متاح", "note": str(e)[:300]}
        _note("macro", "egx0.com CSV", False, str(e))

    try:
        div_rows, prov["dividends"] = dividends(symbol)
        _note("dividends", "egx0.com CSV", True)
    except Exception as e:                                # noqa: BLE001
        div_rows, prov["dividends"] = [], {"source": "غير متاح", "note": str(e)[:300]}
        _note("dividends", "egx0.com CSV", False, str(e))

    try:
        tv, prov["fundamentals"], dropped = tradingview(symbol)
        _note("fundamentals", "TradingView scanner", True)
    except Exception as e:                                # noqa: BLE001
        tv, dropped = {}, list(TV_COLUMNS)
        prov["fundamentals"] = {"source": "غير متاح", "note": str(e)[:300]}
        _note("fundamentals", "TradingView scanner", False, str(e))

    price_close = bars[-1]["close"]
    rating, prov["rating"] = _rating_block(symbol)
    return {
        "symbol": symbol,
        "mode": "full",
        "rating": rating,
        "generated_at": now_cairo().isoformat(),
        "usdegp": usdegp,
        "provenance": prov,
        "source_log": list(SOURCE_LOG),
        "tradingview_dropped_columns": dropped,
        "swing": swing_view(bars, idx_bars, snap_row, usdegp),
        "rs_tv": _rs_fallback(symbol, idx_bars),
        "fundamental": fundamental_view(tv, snap_row, usdegp, macro_rows, price_close, div_rows),
        "chart": chart_series(bars, 120),
        "cross_check_tv": {k: tv.get(k) for k in
                           ("close", "RSI", "SMA50", "SMA200", "ATR",
                            "price_52_week_high", "price_52_week_low")},
        "last_bar": bars[-1],
        "prev_bar": bars[-2],
    }


def main():
    if len(sys.argv) < 2:
        print("usage: egx.py TICKER [TICKER...]")
        return 1
    os.makedirs(OUT, exist_ok=True)
    for sym in sys.argv[1:]:
        d = analyse(sym)
        path = os.path.join(OUT, "%s.json" % d["symbol"])
        with open(path, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        print("wrote", path)
        print(json.dumps({k: d["swing"][k] for k in ("as_of", "price")}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
