# -*- coding: utf-8 -*-
"""抓取最近 N 个交易日（或指定区间）的龙虎榜席位明细并聚合，写入 kpl_lhb_raw.json

用法：
    python kpl_lhb_collect.py                 # 默认最近 40 个交易日
    python kpl_lhb_collect.py --days 30       # 最近 30 个交易日
    python kpl_lhb_collect.py --start 2026-09-01   # 从指定日期到今天
    python kpl_lhb_collect.py --days 20 --end 2026-10-23
"""
import argparse
import datetime
import json
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
BASE = ("https://datacenter-web.eastmoney.com/api/data/v1/get?reportName={r}"
        "&columns=ALL&filter={f}&pageSize={ps}&pageNumber={p}&source=WEB&client=WEB")


def fetch(url, tries=4):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=25) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:                       # noqa: BLE001
            last = e
            time.sleep(1.2 * (i + 1))
    raise RuntimeError("fetch failed: %s (%s)" % (url, last))


def fetch_report(report, date, page_size=500):
    out, page = [], 1
    while True:
        f = "(TRADE_DATE='{d}')".format(d=date)
        url = BASE.format(r=report, f=urllib.parse.quote(f), ps=page_size, p=page)
        js = fetch(url)
        res = js.get("result") or {}
        data = res.get("data") or []
        out.extend(data)
        pages = res.get("pages", 1)
        if page >= pages or not data:
            break
        page += 1
    return out


def has_board(date):
    """该日是否已有龙虎榜数据（用于识别交易日 + 数据是否已发布）"""
    f = "(TRADE_DATE='%s')" % date
    url = BASE.format(r="RPT_DAILYBILLBOARD_DETAILSNEW", f=urllib.parse.quote(f), ps=1, p=1)
    try:
        js = fetch(url, tries=2)
    except Exception:                                # noqa: BLE001
        return date, False
    return date, bool((js.get("result") or {}).get("data"))


def candidates(end, span_days):
    """end 往前 span_days 个自然日内的全部工作日（节假日在探测阶段被过滤）"""
    out, d = [], end
    stop = end - datetime.timedelta(days=span_days)
    while d >= stop:
        if d.weekday() < 5:
            out.append(d.strftime("%Y-%m-%d"))
        d -= datetime.timedelta(days=1)
    return out


def resolve_days(n, start=None, end=None):
    end_d = datetime.date.today() if not end else datetime.date(*map(int, end.split("-")))
    if start:
        cand = [d for d in candidates(end_d, (end_d - datetime.date(*map(int, start.split("-")))).days + 1)
                if d >= start]
        span = None
    else:
        cand = candidates(end_d, n * 2 + 30)
        span = n
    cand.sort()
    print("探测 %d 个候选工作日（%s ~ %s）…" % (len(cand), cand[0], cand[-1]), flush=True)
    with ThreadPoolExecutor(max_workers=8) as ex:
        flags = list(ex.map(has_board, cand))
    days = sorted(d for d, ok in flags if ok)
    print("其中有龙虎榜数据的交易日：%d 个" % len(days), flush=True)
    if span:
        days = days[-span:]
    if not days:
        raise SystemExit("未探测到任何交易日数据，请检查网络或日期范围")
    return days


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=40, help="取最近多少个交易日（默认 40）")
    ap.add_argument("--start", default=None, help="指定起始日 YYYY-MM-DD（与 --days 二选一）")
    ap.add_argument("--end", default=None, help="指定截止日 YYYY-MM-DD（默认今天）")
    a = ap.parse_args()

    DAYS = resolve_days(a.days, a.start, a.end)
    print("统计窗口：%s ~ %s（%d 个交易日）\n" % (DAYS[0], DAYS[-1], len(DAYS)), flush=True)

    stock_info = {}   # (date, code) -> dict
    buy_rows = []     # seat-level buy rows

    for d in DAYS:
        print("fetch", d, flush=True)
        new = fetch_report("RPT_DAILYBILLBOARD_DETAILSNEW", d, 200)
        for r in new:
            stock_info[(d, r["SECURITY_CODE"])] = {
                "name": r.get("SECURITY_NAME_ABBR", ""),
                "chg": r.get("CHANGE_RATE"),
                "close": r.get("CLOSE_PRICE"),
                "d1": r.get("D1_CLOSE_ADJCHRATE"),
                "d2": r.get("D2_CLOSE_ADJCHRATE"),
                "d5": r.get("D5_CLOSE_ADJCHRATE"),
                "explain": r.get("EXPLANATION", ""),
                "net": r.get("BILLBOARD_NET_AMT"),
            }
        buys = fetch_report("RPT_BILLBOARD_DAILYDETAILSBUY", d)
        for r in buys:
            if not r.get("BUY"):
                continue
            buy_rows.append({
                "date": d, "code": r["SECURITY_CODE"],
                "seat": r.get("OPERATEDEPT_NAME", ""),
                "buy": r.get("BUY") or 0, "sell": r.get("SELL") or 0,
                "net": r.get("NET") or 0,
            })
        print("  stocks:", len(new), "buy-seat-rows:", len(buys), flush=True)

    with open("kpl_lhb_raw.json", "w", encoding="utf-8") as f:
        json.dump({"days": DAYS,
                   "updated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
                   "stocks": {"|".join(k): v for k, v in stock_info.items()},
                   "buys": buy_rows}, f, ensure_ascii=False)

    # ---------- 聚合席位 ----------
    seats = {}
    for r in buy_rows:
        s = seats.setdefault(r["seat"], {"days": set(), "recs": [], "buy": 0.0, "net": 0.0})
        s["days"].add(r["date"])
        s["recs"].append(r)
        s["buy"] += r["buy"]
        s["net"] += r["net"]

    print("\n=== 全部席位（上榜天数>=2，按天数排序）===")
    for name, s in sorted(seats.items(), key=lambda x: -len(x[1]["days"])):
        if len(s["days"]) >= 2:
            print(len(s["days"]), "天 | 买入%.0f万" % (s["buy"] / 1e4), "|", name)

    print("\n原始数据已写入 kpl_lhb_raw.json：%d 个交易日 / %d 只个股记录 / %d 条买入席位记录"
          % (len(DAYS), len(stock_info), len(buy_rows)))


if __name__ == "__main__":
    sys.exit(main())
