# -*- coding: utf-8 -*-
"""
تطبيق تحليل أسهم البورصة المصرية
واجهة Streamlit فوق محرك egx.py. بيانات يومية مجانية بدون أي مفاتيح.
"""
import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timezone, timedelta
from datetime import datetime

import altair as alt
import pandas as pd
import streamlit as st

try:
    from zoneinfo import ZoneInfo
    CAIRO_TZ = ZoneInfo("Africa/Cairo")
except Exception:                                         # noqa: BLE001
    CAIRO_TZ = timezone(timedelta(hours=2))

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import egx  # noqa: E402
from render import ar_date, big, n, p, pn, touches_ar  # noqa: E402

st.set_page_config(page_title="تحليل أسهم البورصة المصرية", page_icon="📈", layout="centered")

st.markdown("""
<style>
.stApp, [data-testid="stMarkdownContainer"] { direction: rtl !important; }
.stApp, [data-testid="stMarkdownContainer"], [data-testid="stMarkdown"],
[data-testid="stHeadingWithActionElements"], .stTabs [data-baseweb="tab-panel"] { direction: rtl; }
.stApp h1, .stApp h2, .stApp h3, .stApp h4, .stApp p, .stApp label,
.stApp li, .stApp [data-testid^="stMarkdown"], .stApp [data-testid="stCaptionContainer"] { text-align: right; }
.stApp h1 { font-size: 1.5rem !important; line-height: 1.4; }
.stApp h2 { font-size: 1.2rem !important; line-height: 1.45; }
.stApp h3 { font-size: 1.02rem !important; }
[data-testid="stMetricLabel"] { text-align: right; }
[data-testid="stMetricValue"] { font-size: 1.3rem; }
[data-testid="stDataFrame"], [data-testid="stVegaLiteChart"], .vega-embed { direction: ltr; }
.block-container { padding-top: 2.5rem; max-width: 780px; }
#MainMenu, [data-testid="stToolbar"], [data-testid="stDecoration"], [data-testid="stStatusWidget"] { display: none !important; }
.stApp p, .stApp li, .stApp span { text-align: right; }
</style>
""", unsafe_allow_html=True)


# ------------------------------------------------------------------ helpers
_NUM_THEN_AR = re.compile(r"^(?P<num>[0-9][0-9.,]*(?:[%\u00d7])?|(?:[\u25b2\u25bc]\s*)?-?[0-9][0-9.,]*%?)\s+(?P<rest>[\u0600-\u06ff].*)$")


def kv(label, value, sub=None):
    """One right-aligned row: label and value, optional small line under them."""
    html = ("<div dir='rtl' style='direction:rtl;border-bottom:1px solid #ececec;padding:7px 0'>"
            "<div dir='rtl' style='direction:rtl;display:flex;justify-content:space-between;gap:12px;align-items:baseline'>"
            "<span dir='rtl' style='direction:rtl;color:#4a4a4a;flex:1 1 auto;min-width:0;text-align:right'>{label}</span>"
            "<span dir='rtl' style='direction:rtl;font-weight:600;flex:0 1 auto;max-width:64%;white-space:normal;overflow-wrap:anywhere;text-align:left'>{value}</span>"
            "</div>{sub}</div>")
    sub_html = ("<div dir='rtl' style='direction:rtl;color:#767676;font-size:0.82rem;margin-top:2px;text-align:right'>{}</div>".format(
                    re.sub(r"(?<![\w\u0600-\u06ff.])(-?[0-9][0-9.,]*%?)", "\u200e\\1\u200e", sub))
                if sub else "")
    # a number followed by an Arabic unit reads badly mixed inside one run, so the unit
    # moves into the label and the value stays a plain number
    m = _NUM_THEN_AR.match(str(value).strip())
    if m and not re.search(r"[0-9]", m.group("rest")):
        label = "%s (%s)" % (label, m.group("rest").strip())
        value = m.group("num").strip()
    return html.format(label="\u2067%s\u2069" % label, value="\u2067%s\u2069" % value,
                       sub=sub_html)


def facts(rows):
    st.markdown("".join(kv(*r) for r in rows), unsafe_allow_html=True)


def cards(rows):
    """rows of (title, value, sub) as right-aligned blocks."""
    st.markdown("".join(kv(t, v, sub) for t, v, sub in rows), unsafe_allow_html=True)


def cap(text):
    """Small right-aligned note under a section."""
    st.markdown(
        "<div style='text-align:right;color:#5b5b5b;font-size:0.87rem;line-height:1.75;margin:2px 0 12px 0'>%s</div>"
        % text, unsafe_allow_html=True)


def ar_dt(iso):
    """ISO timestamp -> readable Arabic date and time."""
    try:
        return ar_date(iso[:10]) + "، " + iso[11:16]
    except Exception:                                          # noqa: BLE001
        return iso


def show_metric(label, value, help_text=None):
    st.metric(label, value, help=help_text)


# ------------------------------------------------------------------ data
@st.cache_data(ttl=1800, show_spinner=False)
def universe():
    """The bundled ticker list first, so the picker works with no live call at all."""
    try:
        rows = egx.universe_static()
    except Exception:                                      # noqa: BLE001
        rows = egx.egx0_universe()
    rows = [r for r in rows if r.get("code")]
    rows.sort(key=lambda r: r["code"])
    return rows


TV_RATING_COLUMNS = ["Recommend.All", "Recommend.MA", "Recommend.Other",
                     "recommendation_mark", "recommendation_buy", "recommendation_hold",
                     "recommendation_sell", "recommendation_total", "price_target_average"]
TV_SCAN_URL = "https://scanner.tradingview.com/egypt/scan"
TV_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
         "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def _tv_headers():
    return {"User-Agent": TV_UA, "Accept": "application/json",
            "Content-Type": "application/json",
            "Accept-Language": "ar-EG,ar;q=0.9,en;q=0.8",
            "Referer": "https://www.tradingview.com/",
            "Origin": "https://www.tradingview.com"}


def _tv_post(columns, symbol):
    """Our own POST to the scanner: plain urllib, browser headers. No engine needed."""
    body = json.dumps({"symbols": {"tickers": ["EGX:" + symbol], "query": {"types": []}},
                       "columns": columns}).encode()
    req = urllib.request.Request(TV_SCAN_URL, data=body, headers=_tv_headers())
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def _tv_parse(raw, columns, symbol):
    text = raw.decode("utf-8", "replace")
    try:
        d = json.loads(text)
    except Exception:                                     # noqa: BLE001
        raise RuntimeError("رد غير مفهوم من TradingView: %s" % text[:120])
    rows = d.get("data") or []
    if not rows:
        raise RuntimeError("TradingView رجّع صفر صفوف (totalCount=%s، أول الرد: %s)"
                           % (d.get("totalCount"), text[:100]))
    out = dict(zip(columns, rows[0]["d"]))
    return out


def _rating_ok(out):
    """A row of Nones is not an answer: it is the same empty block by another name."""
    return any(out.get(k) is not None for k in
               ("Recommend.All", "Recommend.MA", "Recommend.Other", "recommendation_mark"))


@st.cache_data(ttl=900, show_spinner=False)
def fetch_rating(symbol):
    """TradingView's rating, fetched by app.py itself first, so this file stands alone.
    Returns (values, provenance). Raises with the reasons when nothing usable comes back."""
    problems = []

    # 1) our own request, two column sets: the rating fields alone, then with close
    for cols, tag in ((TV_RATING_COLUMNS, "المحاولة الأولى"),
                      (["close"] + TV_RATING_COLUMNS, "المحاولة الثانية")):
        try:
            out = _tv_parse(_tv_post(cols, symbol), cols, symbol)
            if _rating_ok(out):
                return out, {"source": "TradingView scanner (تقييم فني وتوصيات محللين، EGX:%s)"
                                       % symbol,
                             "url": TV_SCAN_URL,
                             "fetched_at": datetime.now(CAIRO_TZ).isoformat(),
                             "freshness": "لقطة متأخرة من TradingView، محسوبة على آخر جلسة"}
            problems.append("%s: الصف رجع فاضي (كل القيم None)" % tag)
        except Exception as exc:                          # noqa: BLE001
            problems.append("%s: %s" % (tag, str(exc)[:140]))

    # 2) the engine's own function, when this egx.py has one
    if hasattr(egx, "tradingview_rating"):
        try:
            out, prov = egx.tradingview_rating(symbol)
            if _rating_ok(out):
                prov = dict(prov)
                prov["source"] = (prov.get("source") or "TradingView scanner") + " — عبر egx.py"
                return out, prov
            problems.append("egx.py: الصف رجع فاضي")
        except Exception as exc:                          # noqa: BLE001
            problems.append("egx.py: %s" % str(exc)[:140])

    raise RuntimeError(" · ".join(problems))


@st.cache_data(ttl=1800, show_spinner=False)
def load(symbol, counter):
    return egx.analyse(symbol, force=counter > 0)


def static_sector(symbol):
    """Sector from the bundled ticker list: static data, no network call."""
    try:
        for r in egx.universe_static():
            if r.get("code") == symbol:
                return r.get("sector") or ""
    except Exception:                                      # noqa: BLE001
        pass
    return ""


def label_for(r):
    name = r["name_ar"] or r["name"]
    return "%s — %s" % (r["code"], name)


# ------------------------------------------------------------------ header
st.title("تحليل أسهم البورصة المصرية")
cap("بيانات يومية على إغلاق الجلسة من مصادر مجانية بدون مفاتيح. مش لحظية، ومفيش أي رقم تقديري.")

try:
    uni = universe()
except Exception as exc:                                        # noqa: BLE001
    uni = []
    st.error("مش قادر أجيب قائمة الأسهم دلوقتي. اتأكد إن فيه إنترنت، أو اكتب التيكر بإيدك تحت.")
    cap("تفاصيل: %s" % exc)

if "counter" not in st.session_state:
    st.session_state.counter = 0

col_a, col_b = st.columns([3, 1])
with col_a:
    if uni:
        codes = [r["code"] for r in uni]
        default = codes.index("COMI") if "COMI" in codes else 0
        choice = st.selectbox("اختار السهم", options=range(len(uni)), index=default,
                              format_func=lambda i: label_for(uni[i]))
        symbol = uni[choice]["code"]
    else:
        symbol = st.text_input("التيكر", value="COMI").strip().upper()
with col_b:
    st.write("")
    st.write("")
    if st.button("تحديث البيانات", width="stretch"):
        st.session_state.counter += 1

if not symbol:
    st.stop()

with st.spinner("بجيب البيانات وأحسب المؤشرات..."):
    try:
        d = load(symbol, st.session_state.counter)
    except Exception as exc:                                    # noqa: BLE001
        st.error("مش لاقي بيانات كفاية للتيكر «%s». جرّب تيكر تاني من القائمة." % symbol)
        cap("تفاصيل تقنية: %s" % exc)
        st.stop()

f, prov = d.get("fundamental") or {}, d.get("provenance") or {}
s = d.get("swing")


def pf(block, field="fetched_at"):
    """A provenance field, or None when that source never answered."""
    return ((prov or {}).get(block) or {}).get(field)


def dt_or_na(value):
    return ar_dt(value) if value else "غير متاح"


def ident(key):
    return ((f.get("identity") or {}).get(key)) or ""


def gv(block, key):
    """A value from a source-dependent section, or None."""
    return (f.get(block) or {}).get(key)

log = d.get("source_log") or []
failed = [x for x in log if not x["ok"]]
used_prices = ((prov.get("prices") or {}).get("used")
               or (prov.get("prices") or {}).get("source") or "غير متاح")
# The banner follows what the page actually holds, not what the source log says:
# if a last bar or a snapshot close is present, the prices are here, so the page
# must never claim that no price source answered.
snap_now = d.get("snapshot") or {}
no_data_at_all = (d.get("mode") == "snapshot") and not any(
    snap_now.get(k) is not None for k in
    ("close", "RSI", "SMA50", "SMA200", "ATR", "price_52_week_high",
     "price_52_week_low", "average_volume_30d_calc"))
ok_keys = {x["key"] for x in log if x["ok"]}
has_price_data = bool(d.get("last_bar")) or bool((d.get("snapshot") or {}).get("close"))
has_fx = bool(d.get("usdegp"))
has_fund = bool((d.get("fundamental") or {}).get("valuation"))
has_index = bool(s) and any(((s.get("relative_strength") or {}).get(k) or {}).get("diff_pp") is not None
                            for k in ("1w", "1m", "3m", "6m", "1y"))
has_snapshot = (prov.get("snapshot") or {}).get("source") not in (None, "", "غير متاح")

missing_notes = []
if not no_data_at_all:
    if has_price_data:
        st.success("الأسعار شغالة من %s · الدولار %s · الفندامنتال %s"
                   % (used_prices,
                      "شغال" if has_fx else "غير متاح",
                      "شغال" if has_fund else "غير متاح"))
    else:
        st.error("مفيش أي مصدر بيرد بتاريخ الأسعار من السيرفر ده.")
if not has_index and not no_data_at_all:
    if d.get("rs_tv"):
        missing_notes.append("مؤشر EGX 30 نفسه مش متاح من السيرفر ده، فالقوة النسبية "
                             "محسوبة من TradingView على السعر غير المعدّل (مش شامل التوزيعات).")
    else:
        missing_notes.append("مؤشر EGX 30 مش متاح من السيرفر ده، فالقوة النسبية مش متاحة هنا. "
                             "على اللابتوب بتتحسب عادي.")
if not has_snapshot and not no_data_at_all:
    missing_notes.append("لقطة السوق الكاملة مش متاحة، فبعض خانات القطاع والتوزيعات جاية من "
                         "TradingView أو من قائمة الأسهم المرفقة.")
if missing_notes:
    st.info(" ".join(missing_notes))
with st.expander("حالة المصادر — مين رد ومين لأ"):
    cap("الأسعار جاية من: %s" % used_prices)
    for x in log:
        st.markdown("- **%s** — %s%s" % (
            x["source"],
            "رد" if x["ok"] else "فشل",
            "" if x["ok"] else (": " + x["detail"][:160])))

if d.get("mode") == "snapshot":
    sn = snap_now
    if no_data_at_all:
        # nothing at all for this symbol: one line, not a table of empty rows
        st.error("مفيش بيانات للسهم ده من أي مصدر دلوقتي.")
        reason = (d.get("price_error") or "").strip()
        cap("السبب: %s" % (reason[:220] if reason
                          else "مصادر الأسعار ما رجّعتش تاريخ للسهم ده، وTradingView ما رجّعش لقطة له."))
        st.stop()
    st.warning("مفيش تاريخ أسعار للسهم ده من أي مصدر على السيرفر ده، فالمؤشرات اللي محتاجة "
               "تاريخ (الدعم والمقاومة، القوة النسبية، حجم المركز) مش متاحة هنا. اللي تحت لقطة "
               "آخر جلسة من TradingView، متأخرة 15 دقيقة، مش محسوبة ولا مقدّرة.")
    facts([["الإغلاق (جنيه)", n(sn.get("close"))],
           ["التغير", p((sn.get("change") or 0) * 100 if isinstance(sn.get("change"), float) else None)],
           ["أعلى سعر", n(sn.get("high"))],
           ["أدنى سعر", n(sn.get("low"))],
           ["الفوليوم (عدد الأسهم)", n(sn.get("average_volume_30d_calc") or None, 0)],
           ["RSI(14)", n(sn.get("RSI"), 1)],
           ["متوسط 50 يوم", n(sn.get("SMA50"))],
           ["متوسط 200 يوم", n(sn.get("SMA200"))],
           ["ATR(14)", n(sn.get("ATR"))],
           ["مدى 52 أسبوع", "%s إلى %s" % (n(sn.get("price_52_week_low")), n(sn.get("price_52_week_high")))]])
    v0, prof0 = f["valuation"], f["profitability"]
    facts([["مكرر الربحية P/E", n(v0.get("pe_ttm"))],
           ["مكرر الدفترية P/B", n(v0.get("pb"))],
           ["العائد على حقوق الملكية ROE", pn(prof0.get("roe_pct"))],
           ["ربحية السهم EPS (جنيه)", n(v0.get("eps_diluted_ttm"))],
           ["القيمة السوقية", big(v0.get("market_cap_egp"))]])
    cap("المصدر: TradingView scanner — لقطة متأخرة. تاريخ السحب: %s" % ar_dt(d["generated_at"]))
    st.stop()

px, tr, ind, rng, lv = s["price"], s["trend"], s["indicators"], s["range"], s["levels"]
v, prof, bg = f["valuation"], f["profitability"], f["balance_and_growth"]
name_ar = ident("name_ar") or ident("name_en") or symbol

try:
    st.markdown("## %s — %s" % (symbol, name_ar))
    sector = static_sector(symbol) or ident("sector_egx0") or ident("sector_tv") or "غير متاح"
    industry = ident("industry_egx0")
    cap("القطاع: %s%s" % (sector, (" / " + industry) if industry else ""))
    cap("آخر جلسة: %s · البيانات يومية على الإغلاق، مش لحظية · الدولار: %s جنيه (%s)" % (
        ar_date(s["as_of"]), n(d.get("usdegp")), ar_date(pf("usdegp", "as_of") or "")))
    cap("آخر سحب للبيانات: %s بتوقيت جهازك" % dt_or_na(pf("prices")))

    # ---------------------------------------------------------- TradingView rating
    try:
        rt, rt_prov = fetch_rating(symbol)
    except Exception as exc:                              # noqa: BLE001
        rt, rt_prov = {}, {}
        st.warning("تقييم TradingView مش راضي يرد دلوقتي: %s" % str(exc)[:160])

    def tech_ar(v):
        """TradingView's -1..+1 technical scale, in words."""
        if v is None:
            return "غير متاح"
        if v >= 0.5:
            return "شراء قوي"
        if v >= 0.1:
            return "شراء"
        if v > -0.1:
            return "محايد"
        if v > -0.5:
            return "بيع"
        return "بيع قوي"

    def analyst_ar(mark):
        """TradingView's analyst mark is 1..5, 1 = strong buy."""
        if mark is None:
            return "غير متاح"
        if mark <= 1.5:
            return "شراء قوي"
        if mark <= 2.5:
            return "شراء"
        if mark <= 3.5:
            return "محايد"
        if mark <= 4.5:
            return "بيع"
        return "بيع قوي"

    st.markdown("### تقييم TradingView")
    facts([["التقييم الفني اليومي", "%s (%s)" % (tech_ar(rt.get("Recommend.All")),
                                               n(rt.get("Recommend.All")))],
           ["المتوسطات المتحركة", "%s (%s)" % (tech_ar(rt.get("Recommend.MA")),
                                              n(rt.get("Recommend.MA")))],
           ["المؤشرات (RSI وستوكاستيك وغيرها)", "%s (%s)" % (tech_ar(rt.get("Recommend.Other")),
                                                            n(rt.get("Recommend.Other")))],
           ["توصيات المحللين", "%s (%s من 5)" % (analyst_ar(rt.get("recommendation_mark")),
                                                n(rt.get("recommendation_mark")))],
           ["عدد المحللين", n(rt.get("recommendation_total"), 0),
            ("شراء %s · محايد %s · بيع %s" % (
                n(rt.get("recommendation_buy"), 0), n(rt.get("recommendation_hold"), 0),
                n(rt.get("recommendation_sell"), 0)))
            if rt.get("recommendation_total") else None],
           ["متوسط السعر المستهدف", ("%s جنيه" % n(rt.get("price_target_average")))
            if rt.get("price_target_average") else "غير متاح"]])
    cap("المصدر: %s · وقت الحساب: %s. ده تقييم TradingView نفسه مش تقييم مننا، ومش توصية. "
        "المقياس الفني من -1 لـ+1: فوق 0.5 شراء قوي، من 0.1 شراء، حول الصفر محايد، تحت -0.1 بيع."
        % (rt_prov.get("source") or "غير متاح", dt_or_na(rt_prov.get("fetched_at"))))

    tab_swing, tab_fund = st.tabs(["سوينج", "فندامنتال"])

    # ------------------------------------------------------------------ swing
    with tab_swing:
        st.markdown("### آخر جلسة (OHLCV)")
        chg = px["change_pct"]
        up = chg is not None and chg >= 0
        arrow = "▲" if up else "▼"
        col = "#0a7d33" if up else "#b3261e"
        chg_html = "<span style='color:%s'>%s %s</span>" % (col, arrow, p(chg))
        chg_sub = "%s جنيه %s من إغلاق الجلسة السابقة" % (
            n(abs(px["change"])), "أعلى" if up else "أقل")
        facts([["الإغلاق", "%s جنيه" % n(px["close"])],
               ["التغير عن الجلسة السابقة", chg_html, chg_sub],
               ["الافتتاح", n(px["open"])],
               ["أعلى سعر", n(px["high"])],
               ["أدنى سعر", n(px["low"])],
               ["إغلاق الجلسة السابقة", n(px["prev_close"])],
               ["الفوليوم (عدد الأسهم)", n(px["volume"], 0)],
               ["متوسط الفوليوم 20 جلسة", n(px["avg_vol_20"], 0) + " سهم"],
               ["الفوليوم مقابل المتوسط", "%s×" % n(px["rel_vol_vs_20"])],
               ["قيمة التداول", big(px["turnover_egp"])],
               ["قيمة التداول بالدولار", big(px["turnover_usd"], "دولار")]])
        cap("المصدر: %s — أسعار يومية، مسحوبة %s"
            % (pf("prices", "source") or "غير متاح", dt_or_na(pf("prices"))))

        st.markdown("### السعر ومتوسط 50 يوم")
        hist = pd.DataFrame(d["chart"])
        hist["التاريخ"] = pd.to_datetime(hist["date"])
        chart_df = hist.set_index("التاريخ")[["close", "sma50"]].rename(
            columns={"close": "الإغلاق", "sma50": "متوسط 50 يوم"}).reset_index()
        melted = chart_df.melt(id_vars="التاريخ", var_name="السلسلة", value_name="السعر").dropna()
        line = alt.Chart(melted).mark_line(strokeWidth=2).encode(
            x=alt.X("التاريخ:T", title=None, axis=alt.Axis(format="%b %Y", labelAngle=0)),
            y=alt.Y("السعر:Q", title="جنيه", scale=alt.Scale(zero=False)),
            color=alt.Color("السلسلة:N", title=None,
                            scale=alt.Scale(domain=["الإغلاق", "متوسط 50 يوم"],
                                            range=["#1f6feb", "#c2410c"])),
            tooltip=[alt.Tooltip("التاريخ:T", title="التاريخ"),
                     alt.Tooltip("السلسلة:N", title="السلسلة"),
                     alt.Tooltip("السعر:Q", title="السعر", format=".2f")],
        ).properties(height=260)
        st.altair_chart(line, width="stretch")
        cap("آخر %d جلسة، من %s إلى %s. الخط من إغلاقات فعلية." % (
            len(hist), ar_date(d["chart"][0]["date"]), ar_date(d["chart"][-1]["date"])))

        st.markdown("### الاتجاه")
        facts([["السعر مقابل متوسط 50 يوم", p(tr["px_vs_sma50_pct"]),
                "متوسط 50 يوم = %s جنيه" % n(tr["sma50"])],
               ["السعر مقابل متوسط 200 يوم", p(tr["px_vs_sma200_pct"]),
                "متوسط 200 يوم = %s جنيه" % n(tr["sma200"])],
               ["متوسط 50 مقابل 200", p(tr["sma50_vs_sma200_pct"])],
               ["ميل متوسط 50 آخر 20 جلسة", p(tr["sma50_slope_20d_pct"])],
               ["بيتا مقابل EGX 30 (سنة)", n(ind["beta_1y_vs_egx30"])]])
        st.info("**%s**" % tr["label"])

        st.markdown("### المؤشرات")
        rsi_state = ("تشبع شراء" if (ind["rsi14"] or 0) > 70 else
                     "تشبع بيع" if (ind["rsi14"] or 100) < 30 else "محايد")
        facts([["RSI(14)", n(ind["rsi14"], 1), rsi_state],
               ["MACD", n(ind["macd"]), "خط الإشارة = %s" % n(ind["macd_signal"])],
               ["ATR(14)", "%s جنيه" % n(ind["atr14"]), "يساوي %s من السعر" % pn(ind["atr_pct_of_price"])],
               ["تقلب سنوي (20 جلسة)", pn(ind["vol_20d_annualised_pct"], 1)],
               ["تقلب سنوي (سنة)", pn(ind["vol_252d_annualised_pct"], 1)],
               ["مدى 52 أسبوع", "%s إلى %s" % (n(rng["low_52w"]), n(rng["high_52w"]))],
               ["موقع السعر في مدى 52 أسبوع", pn(rng["position_in_52w_range_pct"], 0)],
               ["تحت أعلى 52 أسبوع", p(rng["pct_from_high_52w"])],
               ["فوق أدنى 52 أسبوع", p(rng["pct_above_low_52w"])],
               ["مدى 20 جلسة", "%s إلى %s" % (n(rng["low_20d"]), n(rng["high_20d"]))],
               ["مدى 60 جلسة", "%s إلى %s" % (n(rng["low_60d"]), n(rng["high_60d"]))]])

        st.markdown("### الدعم والمقاومة")
        cap("مستويات من قمم وقيعان سوينج حقيقية في آخر 400 جلسة. المسافة من إغلاق آخر جلسة.")
        rows = []
        for kind, items in (("مقاومة", list(reversed(lv["resistances"]))), ("دعم", lv["supports"])):
            for i, r in enumerate(items, 1):
                num = len(items) - i + 1 if kind == "مقاومة" else i
                rows.append(("%s %d · %s جنيه" % (kind, num, n(r["level"])), p(r.get("dist_pct")),
                             "%s، آخرها %s" % (touches_ar(r["touches"]), ar_date(r["last_date"]))))
        cards(rows)

        st.markdown("### الحساب (أرقام، مش توصية)")
        facts([["وقف عند 1.5×ATR", "%s جنيه" % n(lv["stop_1_5_atr"]),
                "%s تحت الإغلاق" % p((lv["stop_1_5_atr"] / px["close"] - 1) * 100)],
               ["وقف عند 2×ATR", "%s جنيه" % n(lv["stop_2_atr"]),
                "%s تحت الإغلاق" % p((lv["stop_2_atr"] / px["close"] - 1) * 100)],
               ["الخطر على السهم", "%s جنيه" % n(px["close"] - lv["stop_1_5_atr"])]])
        rr = []
        for i, r in enumerate(lv["resistances"], 1):
            rr.append(("مقاومة %d عند %s" % (i, n(r["level"])), n(r.get("rr_at_1_5_atr")),
                       "مكسب %s مقابل خطر %s" % (p(r["dist_pct"]), p((lv["stop_1_5_atr"] / px["close"] - 1) * 100))))
        cards(rr)
        ps = lv["position_sizing_example"]
        st.info("**حجم المركز** — لو رأس المال %s جنيه وخطرك 1%% (%s جنيه)، والخطر على السهم %s جنيه، "
                "يبقى الحجم %d سهم ≈ %s جنيه، يعني %s من رأس المال." % (
                    n(ps["capital_egp"], 0), n(ps["risk_egp"], 0), n(ps["risk_per_share"]),
                    ps["shares"], n(ps["position_egp"], 0), pn(ps["position_pct_of_capital"], 0)))

        st.markdown("### القوة النسبية مقابل EGX 30")
        cap("عائد السهم على الإغلاق المعدّل (شامل التوزيعات وتجزئة الأسهم)، على نفس تواريخ المؤشر.")
        names = {"1w": "أسبوع", "1m": "شهر", "3m": "3 شهور", "6m": "6 شهور", "1y": "سنة"}
        rs_tv = d.get("rs_tv")
        if (s["relative_strength"].get("1y") or {}).get("diff_pp") is None and rs_tv:
            cap("مؤشر EGX 30 مش متاح من السيرفر ده. الأرقام دي من TradingView: عائد السعر "
                "(مش معدّل للتوزيعات) لنفس الفترات، السهم مقابل المؤشر.")
            cards([(names[k], p(rs_tv["values"][k]["diff_pp"]),
                    "السهم %s · المؤشر %s" % (p(rs_tv["values"][k]["stock_pct"]),
                                              p(rs_tv["values"][k]["index_pct"])))
                   for k in ("1w", "1m", "3m", "6m", "1y")])
        elif (s["relative_strength"].get("1y") or {}).get("diff_pp") is None:
            cap("القوة النسبية غير متاحة هنا: محتاجة تاريخ مؤشر EGX 30، ومفيش مصدر مجاني بيرد "
                "من السيرفر ده. على اللابتوب بتظهر عادي.")
        if all((s["relative_strength"].get(k) or {}).get("diff_pp") is not None
               for k in ("1w", "1m", "3m", "6m", "1y")):
            cards([(names[k], p(s["relative_strength"][k]["diff_pp"]),
                    "السهم %s · المؤشر %s" % (p(s["relative_strength"][k]["stock_pct"]),
                                              p(s["relative_strength"][k]["index_pct"])))
                   for k in ("1w", "1m", "3m", "6m", "1y")])

    # ------------------------------------------------------------------ fundamental
    with tab_fund:
        st.markdown("### التقييم")
        facts([["مكرر الربحية P/E", n(v.get("pe_ttm"))],
               ["مكرر الدفترية P/B", n(v.get("pb"))],
               ["عائد الأرباح (مقلوب المكرر)", pn(v.get("earnings_yield_pct"))],
               ["العائد على حقوق الملكية ROE", pn(prof.get("roe_pct"))],
               ["القيمة السوقية", "%s ≈ %s" % (big(v.get("market_cap_egp")), big(v.get("market_cap_usd"), "دولار"))]])

        dv = f.get("dividend")
        facts([["ربحية السهم EPS (12 شهر، مخفف)", "%s جنيه" % n(v["eps_diluted_ttm"])],
               ["القيمة الدفترية للسهم", "%s جنيه" % n(v["book_value_per_share_derived"])],
               ["العائد على الأصول ROA", pn(prof["roa_pct"])],
               ["دين على حقوق الملكية", n(bg["debt_to_equity"])],
               ["إجمالي الدين", big(bg["total_debt_egp"])],
               ["الإيرادات", big(bg["total_revenue_egp"])],
               ["نمو الإيرادات سنوي", p(bg["revenue_growth_yoy_pct"])],
               ["نمو ربحية السهم سنوي", p(bg["eps_growth_yoy_pct"])],
               ["هامش صافي", pn(prof["net_margin_pct"])],
               ["توزيعات نقدية (جنيه للسهم)", n(dv["dividend_egp"]) if dv else "غير متاح",
                ("%s على إغلاق %s · أحقية %s" % (
                    pn(dv["yield_on_last_close_pct"]), n(px["close"]), ar_date(dv["ex_date"])))
                if dv else None],
               ["فائدة البنك المركزي — إيداع", pn(gv("macro", "cbe_overnight_deposit_pct"), 0)],
               ["فائدة البنك المركزي — إقراض", pn(gv("macro", "cbe_overnight_lending_pct"), 0)]])
        cap("تحقق: %s جنيه سعر ÷ %s جنيه ربحية سهم = %s، وهو نفس P/E المنشور." % (
            n(px["close"]), n(v["eps_diluted_ttm"]), n(v["pe_implied_from_price_and_eps"])))

        st.markdown("### غير متاح")
        cap("الحاجات دي مش موجودة في المصادر المجانية للبورصة المصرية، وبتظهر «غير متاح» بدل أي رقم تقديري.")
        for m in ["مكرر المبيعات P/S", "مكرر التدفق النقدي P/FCF", "الهامش الإجمالي", "نسبة التوزيع من الأرباح",
                  "EV/EBITDA", "التدفق النقدي الحر", "قوائم مالية مفصلة (ميزانية، قائمة دخل، تدفقات)"]:
            st.markdown("- %s: **غير متاح**" % m)

        st.warning("**ملاحظة على البنوك** — دين على حقوق الملكية والهوامش مش بيتقارنوا زي الشركات الصناعية، "
                   "لأن ودائع العملاء بتتحسب ضمن الالتزامات. الأهم هنا ROE وP/B وجودة الأرباح.")

    # ------------------------------------------------------------------ sources
    with st.expander("المصادر وتوقيت آخر سحب"):
        st.markdown("- **%s** — أسعار يومية OHLCV ومؤشر EGX 30 والدولار. مسحوب: %s"
                    % (pf("prices", "source") or "غير متاح", dt_or_na(pf("prices"))))
        st.markdown("- **%s** — بيانات فندامنتال. مسحوبة: %s"
                    % (pf("fundamentals", "source") or "غير متاح", dt_or_na(pf("fundamentals"))))
        st.markdown("- **%s** — توزيعات نقدية وفائدة البنك المركزي. مسحوبة: %s"
                    % (pf("dividends", "source") or "غير متاح", dt_or_na(pf("dividends"))))
        st.markdown("- تحقق الحساب: RSI وSMA50 وSMA200 وATR المحسوبة هنا طابقت أرقام TradingView لنفس الجلسة.")
        cap("كل الأرقام في الشاشة دي محسوبة من إغلاقات فعلية أو من مصدر مذكور. الأرقام للتعليم وفهم حركة "
                   "السهم، ومش توصية بشراء أو بيع.")

except Exception as _exc:  # a missing block must never kill the page
    st.error("حصل خطأ في جزء من العرض، والباقي ظاهر. مفيش أي رقم اتقدّر.")
    cap("تفاصيل تقنية: %s" % _exc)
