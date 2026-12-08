# -*- coding: utf-8 -*-
"""补充抓取：① 每日卖出席位明细 ② 个股行情快照（现价/涨跌幅/换手率/流通市值）"""
import json
import subprocess
import time
import urllib.parse

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"


def curl_json(url, tries=4):
    for i in range(tries):
        out = subprocess.run(["curl", "-s", "--max-time", "25", "-A", UA, url],
                             capture_output=True, text=True, encoding="utf-8", errors="ignore").stdout
        if out.strip():
            try:
                return json.loads(out)
            except Exception:
                pass
        time.sleep(1.2)
    return {}


def fetch_report(report, date, page_size=500):
    out, page = [], 1
    while True:
        f = "(TRADE_DATE='%s')" % date
        url = ("https://datacenter-web.eastmoney.com/api/data/v1/get?reportName=%s"
               "&columns=ALL&filter=%s&pageSize=%d&pageNumber=%d&source=WEB&client=WEB"
               % (report, urllib.parse.quote(f), page_size, page))
        js = curl_json(url)
        res = js.get("result") or {}
        data = res.get("data") or []
        out.extend(data)
        if page >= (res.get("pages") or 1) or not data:
            break
        page += 1
    return out


raw = json.load(open("kpl_lhb_raw.json", encoding="utf-8"))
DAYS = raw["days"]

# ---------- 1) 卖出席位（按日期增量：已有历史的直接复用） ----------
try:
    old_sells = json.load(open("kpl_sell_cache.json", encoding="utf-8"))
except Exception:
    old_sells = []
by_date = {}
for r in old_sells:
    by_date.setdefault(r["date"], []).append(r)

sells = []
for d in DAYS:
    if by_date.get(d):
        sells.extend(by_date[d])
        print("sell", d, "cached", len(by_date[d]), flush=True)
        continue
    rows = fetch_report("RPT_BILLBOARD_DAILYDETAILSSELL", d)
    for r in rows:
        if not r.get("SELL"):
            continue
        sells.append({
            "date": d, "code": r["SECURITY_CODE"],
            "seat": r.get("OPERATEDEPT_NAME", ""),
            "buy": r.get("BUY") or 0, "sell": r.get("SELL") or 0, "net": r.get("NET") or 0,
        })
    print("sell", d, len(rows), flush=True)

json.dump(sells, open("kpl_sell_cache.json", "w", encoding="utf-8"), ensure_ascii=False)

# ---------- 2) 行情快照 ----------
codes = sorted({r["code"] for r in raw["buys"]})


def secid(c):
    return ("1." if c[:2] in ("60", "68", "90") else "0.") + c


quotes = {}
for i in range(0, len(codes), 50):
    part = codes[i:i + 50]
    url = ("https://push2.eastmoney.com/api/qt/ulist.np/get?fltt=2&invt=2&secids=%s"
           "&fields=f12,f13,f14,f2,f3,f8,f21" % ",".join(secid(c) for c in part))
    d = (curl_json(url).get("data") or {})
    for it in (d.get("diff") or []):
        if isinstance(it, dict) and it.get("f12"):
            quotes[it["f12"]] = {
                "price": it.get("f2"), "pct": it.get("f3"),
                "turn": it.get("f8"), "mcap": it.get("f21"),
            }
    print("quote", i + len(part), "/", len(codes), flush=True)

if len(quotes) >= max(50, len(codes) // 3):
    json.dump(quotes, open("kpl_quote_cache.json", "w", encoding="utf-8"), ensure_ascii=False)
else:
    print("行情抓取不足（%d/%d），保留旧缓存不覆盖" % (len(quotes), len(codes)))
print("卖出记录:", len(sells), "行情覆盖:", len(quotes), "/", len(codes))
print("样例:", quotes.get("002354"))
