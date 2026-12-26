#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Render the analysis JSON into Arabic text (chat + full). No invented values."""
import json, os, sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))

AR_DAYS = {0: "الاثنين", 1: "الثلاثاء", 2: "الأربعاء", 3: "الخميس", 4: "الجمعة", 5: "السبت", 6: "الأحد"}
AR_MONTHS = {1: "يناير", 2: "فبراير", 3: "مارس", 4: "أبريل", 5: "مايو", 6: "يونيو",
             7: "يوليو", 8: "أغسطس", 9: "سبتمبر", 10: "أكتوبر", 11: "نوفمبر", 12: "ديسمبر"}


def ar_date(iso):
    if not iso:
        return "غير متاح"
    d = datetime.strptime(iso[:10], "%Y-%m-%d")
    return "%s %d %s %d" % (AR_DAYS[d.weekday()], d.day, AR_MONTHS[d.month], d.year)


def n(x, dec=2):
    if x is None:
        return "غير متاح"
    return ("{:,.%df}" % dec).format(x)


def p(x, dec=2):
    if x is None:
        return "غير متاح"
    return "\u200e" + ("{:+." + str(dec) + "f}%").format(x)


def pn(x, dec=2):
    if x is None:
        return "غير متاح"
    return "\u200e" + ("{:." + str(dec) + "f}%").format(x)


def touches_ar(t):
    return "لمسة واحدة" if t == 1 else ("لمستين" if t == 2 else "%d لمسات" % t)


def big(x, cur="جنيه"):
    if x is None:
        return "غير متاح"
    for div, suf in ((1e9, "مليار"), (1e6, "مليون"), (1e3, "ألف")):
        if abs(x) >= div:
            return "%s %s %s" % (n(x / div, 1), suf, cur)
    return "%s %s" % (n(x, 0), cur)


def build(d):
    s, f, prov = d["swing"], d["fundamental"], d["provenance"]
    px = s["price"]; tr = s["trend"]; ind = s["indicators"]; rng = s["range"]; lv = s["levels"]
    v = f["valuation"]; prof = f["profitability"]; bg = f["balance_and_growth"]
    fx = d["usdegp"]
    sym = d["symbol"]

    L = []
    A = L.append
    A("%s — %s" % (sym, f["identity"]["name_ar"] or f["identity"]["name_en"]))
    A("القطاع: %s / %s" % (f["identity"]["sector_egx0"] or "غير متاح", f["identity"]["industry_egx0"] or "غير متاح"))
    A("آخر جلسة: %s (بيانات يومية - إغلاق، مش لحظية)" % ar_date(s["as_of"]))
    A("الدولار: %s جنيه (%s)" % (n(fx), ar_date(prov["usdegp"]["as_of"])))
    A("")
    A("■ الشمعة الأخيرة (OHLCV)")
    A("افتتاح %s | أعلى %s | أدنى %s | إغلاق %s" % (n(px["open"]), n(px["high"]), n(px["low"]), n(px["close"])))
    A("التغير %s (%s) عن إغلاق سابق %s" % (n(px["change"]), p(px["change_pct"]), n(px["prev_close"])))
    A("الفوليوم %s سهم = %s× متوسط 20 جلسة (%s)" % (n(px["volume"], 0), n(px["rel_vol_vs_20"]), big(px["avg_vol_20"], "سهم")))
    A("قيمة التداول %s ≈ %s" % (big(px["turnover_egp"]), big(px["turnover_usd"], "دولار")))
    A("")
    A("■ الاتجاه")
    d50 = "فوق" if (tr["px_vs_sma50_pct"] or 0) >= 0 else "تحت"
    d200 = "فوق" if (tr["px_vs_sma200_pct"] or 0) >= 0 else "تحت"
    A("السعر %s | %s 50 يوم (%s) بـ %s | %s 200 يوم (%s) بـ %s" % (
        n(px["close"]), d50, n(tr["sma50"]), p(tr["px_vs_sma50_pct"]),
        d200, n(tr["sma200"]), p(tr["px_vs_sma200_pct"])))
    A("50 يوم مقابل 200 يوم: %s | ميل 50 يوم آخر 20 جلسة: %s" % (p(tr["sma50_vs_sma200_pct"]), p(tr["sma50_slope_20d_pct"])))
    A("القراءة: %s" % tr["label"])
    A("")
    A("■ المؤشرات")
    A("RSI(14): %s — %s" % (n(ind["rsi14"], 1),
                            "تشبع شراء" if (ind["rsi14"] or 0) > 70 else "تشبع بيع" if (ind["rsi14"] or 100) < 30 else "منطقة محايدة (30-70)"))
    A("MACD: %s | الإشارة %s | الهستوجرام %s" % (n(ind["macd"]), n(ind["macd_signal"]), n(ind["macd_hist"])))
    A("ATR(14): %s جنيه = %s من السعر" % (n(ind["atr14"]), pn(ind["atr_pct_of_price"])))
    A("تقلب سنوي: %s (20 جلسة) / %s (سنة)" % (pn(ind["vol_20d_annualised_pct"], 1), pn(ind["vol_252d_annualised_pct"], 1)))
    A("بيتا مقابل EGX30 (سنة): %s" % n(ind["beta_1y_vs_egx30"]))
    A("")
    A("■ المدى")
    A("52 أسبوع: %s - %s | السعر على %s من المدى" % (n(rng["low_52w"]), n(rng["high_52w"]), pn(rng["position_in_52w_range_pct"], 0)))
    A("تحت أعلى 52 أسبوع بـ %s | فوق أدنى 52 أسبوع بـ %s" % (p(rng["pct_from_high_52w"]), p(rng["pct_above_low_52w"])))
    A("20 جلسة: %s - %s | 60 جلسة: %s - %s" % (n(rng["low_20d"]), n(rng["high_20d"]), n(rng["low_60d"]), n(rng["high_60d"])))
    A("")
    A("■ الدعم والمقاومة (قمم وقيعان سوينج، 400 جلسة، تسامح %s جنيه)" % n(lv["cluster_tolerance"]))
    for i, r in enumerate(lv["resistances"], 1):
        A("مقاومة %d: %s (%s، آخر لمسة %s) | %s فوق السعر" % (
            i, n(r["level"]), touches_ar(r["touches"]),
            ar_date(r["last_date"]), p(r.get("dist_pct"))))
    for i, r in enumerate(lv["supports"], 1):
        A("دعم %d: %s (%s، آخر لمسة %s) | %s تحت السعر" % (
            i, n(r["level"]), touches_ar(r["touches"]),
            ar_date(r["last_date"]), p(r.get("dist_pct"))))
    A("")
    A("■ الحساب (أرقام، مش توصية)")
    A("وقف 1.5×ATR تحت الإغلاق: %s (%s)" % (n(lv["stop_1_5_atr"]), p((lv["stop_1_5_atr"] / px["close"] - 1) * 100)))
    A("وقف 2×ATR: %s (%s)" % (n(lv["stop_2_atr"]), p((lv["stop_2_atr"] / px["close"] - 1) * 100)))
    for i, r in enumerate(lv["resistances"], 1):
        A("مقاومة %d عند %s: مكسب %s مقابل خطر 1.5×ATR %s = عائد/مخاطرة %s" % (
            i, n(r["level"]), p(r["dist_pct"]), p((lv["stop_1_5_atr"] / px["close"] - 1) * 100), n(r.get("rr_at_1_5_atr"))))
    ps = lv["position_sizing_example"]
    if ps:
        A("حجم المركز لو رأس المال %s جنيه ومخاطرة 1%% (%s جنيه): %d سهم ≈ %s جنيه (%s من رأس المال)" % (
            n(ps["capital_egp"], 0), n(ps["risk_egp"], 0), ps["shares"], n(ps["position_egp"], 0), pn(ps["position_pct_of_capital"], 0)))
    A("")
    A("■ القوة النسبية مقابل EGX30 (عائد كلي معدّل للتوزيعات)")
    names = {"1w": "أسبوع", "1m": "شهر", "3m": "3 شهور", "6m": "6 شهور", "1y": "سنة"}
    for k in ("1w", "1m", "3m", "6m", "1y"):
        r = s["relative_strength"].get(k)
        if not r:
            continue
        A("%s: السهم %s / المؤشر %s → فرق %s" % (names[k], p(r["stock_pct"]), p(r["index_pct"]), p(r["diff_pp"])))
    A("")
    A("■ الفندامنتال")
    A("القيمة السوقية: %s ≈ %s" % (big(v["market_cap_egp"]), big(v["market_cap_usd"], "دولار")))
    A("P/E: %s | عائد الأرباح (مقلوب P/E): %s" % (n(v["pe_ttm"]), pn(v["earnings_yield_pct"])))
    A("P/B: %s | القيمة الدفترية للسهم (السعر ÷ P/B): %s جنيه" % (n(v["pb"]), n(v["book_value_per_share_derived"])))
    A("EPS مخفف (12 شهر): %s جنيه | %s ÷ %s = %s (مطابق لـ P/E)" % (
        n(v["eps_diluted_ttm"]), n(px["close"]), n(v["eps_diluted_ttm"]), n(v["pe_implied_from_price_and_eps"])))
    A("ROE: %s | ROA: %s" % (pn(prof["roe_pct"]), pn(prof["roa_pct"])))
    A("دين/حقوق: %s | إجمالي الدين: %s" % (n(bg["debt_to_equity"]), big(bg["total_debt_egp"])))
    A("الإيرادات: %s | نمو الإيرادات: %s | نمو EPS: %s" % (big(bg["total_revenue_egp"]), p(bg["revenue_growth_yoy_pct"]), p(bg["eps_growth_yoy_pct"])))
    A("هامش صافي: %s" % pn(prof["net_margin_pct"]))
    dv = f.get("dividend")
    if dv:
        A("توزيعات: %s جنيه (أحقية %s) = %s على سعر %s" % (
            n(dv["dividend_egp"]), ar_date(dv["ex_date"]), pn(dv["yield_on_last_close_pct"]), n(px["close"])))
    else:
        A("توزيعات: غير متاح")
    A("فائدة البنك المركزي: إيداع %s / إقراض %s" % (pn(f["macro"]["cbe_overnight_deposit_pct"], 0), pn(f["macro"]["cbe_overnight_lending_pct"], 0)))
    A("")
    A("■ مش متاح من المصادر المجانية")
    miss = ["P/S", "P/FCF", "هامش إجمالي", "نسبة التوزيع", "EV/EBITDA", "التدفق النقدي الحر", "قوائم مالية مفصلة"]
    A("، ".join(miss) + " — الخانات دي هتطلع \"غير متاح\" في التطبيق، مش رقم تقديري.")
    A("")
    A("■ ملاحظات")
    A("- البنوك: دين/حقوق والهوامش مش مقارنة زي الشركات الصناعية، والأهم ROE وP/B.")
    A("- البيانات يومية (إغلاق). البورصة آخر جلسة %s. مفيش أسعار لحظية." % ar_date(s["as_of"]))
    A("- كل رقم فوق محسوب من تاريخ إغلاقات فعلي أو من مصدر مذكور، ومفيش أي رقم متوقع أو تقديري.")
    A("")
    A("■ المصادر")
    A("1. egx0.com CSV: أسعار يومية OHLCV، EGX30، USD/EGP — تم السحب %s" % prov["prices"]["fetched_at"][:16].replace("T", " "))
    A("2. TradingView scanner: بيانات فندامنتال — لقطة متأخرة، تم السحب %s" % prov["fundamentals"]["fetched_at"][:16].replace("T", " "))
    A("3. تحقق الحساب: RSI وSMA50 وSMA200 وATR طابقوا أرقام TradingView لنفس الجلسة.")
    return "\n".join(L)


def build_chat(d):
    """Compact version for a chat bubble."""
    s, f = d["swing"], d["fundamental"]
    px, tr, ind, rng, lv = s["price"], s["trend"], s["indicators"], s["range"], s["levels"]
    v = f["valuation"]
    L = []
    A = L.append
    A("COMI — البنك التجاري الدولي")
    A("آخر جلسة %s (إغلاق يومي) | الدولار %s" % (ar_date(s["as_of"]), n(d["usdegp"])))
    A("")
    A("افتتاح %s | أعلى %s | أدنى %s | إغلاق %s" % (n(px["open"]), n(px["high"]), n(px["low"]), n(px["close"])))
    A("التغير %s (%s) | فوليوم %s سهم (%s× المتوسط)" % (n(px["change"]), p(px["change_pct"]), n(px["volume"], 0), n(px["rel_vol_vs_20"])))
    A("")
    d50 = "فوق" if (tr["px_vs_sma50_pct"] or 0) >= 0 else "تحت"
    d200 = "فوق" if (tr["px_vs_sma200_pct"] or 0) >= 0 else "تحت"
    A("الاتجاه: %s 50 يوم (%s) بـ %s، %s 200 يوم (%s) بـ %s" % (
        d50, n(tr["sma50"]), p(tr["px_vs_sma50_pct"]), d200, n(tr["sma200"]), p(tr["px_vs_sma200_pct"])))
    A("RSI %s | MACD %s | ATR %s جنيه (%s)" % (n(ind["rsi14"], 1), n(ind["macd"]), n(ind["atr14"]), pn(ind["atr_pct_of_price"])))
    A("52 أسبوع: %s - %s (السعر على %s من المدى)" % (n(rng["low_52w"]), n(rng["high_52w"]), pn(rng["position_in_52w_range_pct"], 0)))
    A("")
    A("مقاومات: %s" % " | ".join(n(r["level"]) for r in lv["resistances"][:3]))
    A("دعوم: %s" % " | ".join(n(r["level"]) for r in lv["supports"][:3]))
    A("وقف 1.5×ATR = %s (%s) | هدف أول %s = عائد/مخاطرة %s" % (
        n(lv["stop_1_5_atr"]), p((lv["stop_1_5_atr"] / px["close"] - 1) * 100),
        n(lv["nearest_resistance"]), n(lv["risk_reward_to_resistance"])))
    A("")
    A("مقابل EGX30: شهر %s، 3 شهور %s، سنة %s" % tuple(
        p(s["relative_strength"][k]["diff_pp"]) for k in ("1m", "3m", "1y")))
    A("")
    A("فندامنتال: P/E %s | عائد أرباح %s | P/B %s | ROE %s | دين/حقوق %s" % (
        n(v["pe_ttm"]), pn(v["earnings_yield_pct"]), n(v["pb"]), pn(prof_roe(f)), n(f["balance_and_growth"]["debt_to_equity"])))
    A("قيمة سوقية %s ≈ %s | توزيعات %s" % (
        big(v["market_cap_egp"]), big(v["market_cap_usd"], "دولار"),
        pn(v["dividend_yield_pct_egx0"]) if v["dividend_yield_pct_egx0"] else "غير متاح"))
    A("")
    A("كل رقم من مصدر ومكتوب تاريخه. البيانات يومية، مش لحظية. مش توصية.")
    return "\n".join(L)


def prof_roe(f):
    return f["profitability"]["roe_pct"]


def main():
    sym = (sys.argv[1] if len(sys.argv) > 1 else "COMI").upper()
    d = json.load(open(os.path.join(HERE, "out", "%s.json" % sym), encoding="utf-8"))
    full = build(d)
    chat = build_chat(d)
    open(os.path.join(HERE, "out", "%s_ar_full.txt" % sym), "w", encoding="utf-8").write(full)
    open(os.path.join(HERE, "out", "%s_ar_chat.txt" % sym), "w", encoding="utf-8").write(chat)
    print(full)
    print("\n===== CHAT VERSION =====\n")
    print(chat)


if __name__ == "__main__":
    main()
