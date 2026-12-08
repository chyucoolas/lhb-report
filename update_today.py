# -*- coding: utf-8 -*-
"""每日增量更新：把最近若干交易日的龙虎榜并入 kpl_lhb_raw.json + 回填连板标注。

用法：
    python update_today.py            # 并入 今天+昨天（默认2天，回填昨天次日表现）
    python update_today.py --days 3
然后运行 python kpl_lhb_report.py 重建 HTML。

连板回填：对 raw stocks 中所有缺失 lb 键的 (日期|代码)，用日K（腾讯→新浪）计算
「N天M板/首板」，复用 kpl_kline_cache.json，只请求缺失/过期的代码。
"""
import argparse
import datetime
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
BASE = ("https://datacenter-web.eastmoney.com/api/data/v1/get?reportName={r}"
        "&columns=ALL&filter={f}&pageSize={ps}&pageNumber={p}&source=WEB&client=WEB")
RAW = "kpl_lhb_raw.json"
KLINE_CACHE = "kpl_kline_cache.json"
IND_CACHE = "kpl_ind_cache.json"
LOOKBACK = 15
MAX_SPAN = 10


# ================= 龙虎榜采集 =================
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
        f = "(TRADE_DATE='%s')" % date
        url = BASE.format(r=report, f=urllib.parse.quote(f), ps=page_size, p=page)
        js = fetch(url)
        res = js.get("result") or {}
        data = res.get("data") or []
        out.extend(data)
        if page >= res.get("pages", 1) or not data:
            break
        page += 1
    return out


def merge_lhb(dates):
    """并入指定日期的龙虎榜明细，返回 (新增股票数, 新增买席位数, 实际有数据的日期)"""
    raw = json.load(open(RAW, encoding="utf-8"))
    stocks = dict(raw.get("stocks", {}))
    buys = list(raw.get("buys", []))

    for d in dates:
        for k in [k for k in stocks if k.split("|")[0] == d]:
            del stocks[k]
    buys = [r for r in buys if r["date"] not in dates]

    new_stock_info, new_buys = {}, []
    for d in dates:
        print("fetch", d, flush=True)
        new = fetch_report("RPT_DAILYBILLBOARD_DETAILSNEW", d, 200)
        for r in new:
            new_stock_info[(d, r["SECURITY_CODE"])] = {
                "name": r.get("SECURITY_NAME_ABBR", ""),
                "chg": r.get("CHANGE_RATE"),
                "close": r.get("CLOSE_PRICE"),
                "d1": r.get("D1_CLOSE_ADJCHRATE"),
                "d2": r.get("D2_CLOSE_ADJCHRATE"),
                "d5": r.get("D5_CLOSE_ADJCHRATE"),
                "explain": r.get("EXPLANATION", ""),
                "net": r.get("BILLBOARD_NET_AMT"),
            }
        bys = fetch_report("RPT_BILLBOARD_DAILYDETAILSBUY", d)
        for r in bys:
            if not r.get("BUY"):
                continue
            new_buys.append({
                "date": d, "code": r["SECURITY_CODE"],
                "seat": r.get("OPERATEDEPT_NAME", ""),
                "buy": r.get("BUY") or 0, "sell": r.get("SELL") or 0,
                "net": r.get("NET") or 0,
            })
        print("  stocks: %d buy-rows: %d" % (len(new), len(bys)), flush=True)

    for k, v in new_stock_info.items():
        stocks["|".join(k)] = v
    buys.extend(new_buys)

    # 无数据的日期（如盘中/节假日）不进窗口
    got_days = sorted({d for (d, _) in new_stock_info})
    raw["days"] = sorted(set(raw.get("days", [])) | set(got_days))
    raw["stocks"] = stocks
    raw["buys"] = buys
    raw["updated"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    json.dump(raw, open(RAW, "w", encoding="utf-8"), ensure_ascii=False)
    return len(new_stock_info), len(new_buys), got_days


# ================= 连板计算（与 kpl_lianban.py 同口径） =================
def pct_series(rows):
    out, prev = [], None
    for d, c in rows:
        out.append([d, (c / prev - 1) * 100 if prev else 0.0])
        prev = c
    return out


def limit_threshold(code, name):
    n = (name or "").upper().replace(" ", "")
    if code[:2] in ("30", "68"):
        return 19.85
    if code[:2] in ("43", "83", "87", "92"):
        return 29.85
    if "ST" in n:
        return 4.85
    return 9.85


def calc_lb(series, idx, th):
    M, non, first = 0, 0, -1
    j = idx
    while j >= 0 and (idx - j) <= LOOKBACK:
        if series[j][1] >= th:
            M += 1
            first = j
            non = 0
        else:
            non += 1
            if M > 0 and non >= 2:
                break
        j -= 1
    if M <= 0 or first < 0:
        return ""
    N = idx - first + 1
    if M == 1:
        return "首板"
    if N > MAX_SPAN:
        return ""
    return "%d天%d板" % (N, M)


def tx_symbol(code):
    if code[:2] in ("60", "68", "90"):
        return "sh" + code
    if code[:2] in ("43", "83", "87", "92"):
        return "bj" + code
    return "sz" + code


def fetch_kline_tx(code):
    sym = tx_symbol(code)
    url = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,day,,,80,qfq" % sym
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "Referer": "https://gu.qq.com/",
    })
    d = json.loads(urllib.request.urlopen(req, timeout=20).read().decode("utf-8"))
    node = (d.get("data") or {}).get(sym) or {}
    kl = node.get("qfqday") or node.get("day") or []
    rows = []
    for row in kl:
        try:
            rows.append((row[0], float(row[2])))
        except Exception:                            # noqa: BLE001
            continue
    return pct_series(rows)


def fetch_kline_sina(code):
    sym = tx_symbol(code)
    url = ("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
           "CN_MarketData.getKLineData?symbol=%s&scale=240&ma=no&datalen=90" % sym)
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "Referer": "https://finance.sina.com.cn/",
    })
    txt = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "ignore")
    m = re.search(r"\[.*\]", txt, re.S)
    if not m:
        return []
    try:
        arr = json.loads(m.group(0))
    except Exception:                                # noqa: BLE001
        return []
    rows = []
    for it in arr:
        try:
            rows.append((it["day"], float(it["close"])))
        except Exception:                            # noqa: BLE001
            continue
    return pct_series(rows)


def fetch_kline(code):
    for fn in (fetch_kline_tx, fetch_kline_sina):
        try:
            out = fn(code)
            if out:
                return out
        except Exception:                            # noqa: BLE001
            pass
    return []


def backfill_lb(dates):
    """为缺失 lb 的 (日期|代码) 计算连板标注（只处理指定日期，不动其他日期）"""
    raw = json.load(open(RAW, encoding="utf-8"))
    stocks = raw.get("stocks", {})
    lb = raw.setdefault("lb", {})
    names = {}
    for k, v in stocks.items():
        names.setdefault(k.split("|")[1], v.get("name", ""))

    keys = []
    for k in stocks:
        d, c = k.split("|")
        if d in dates and k not in lb:
            keys.append((d, c))
    if not keys:
        print("连板标注：无缺失")
        return 0
    codes = sorted({c for _, c in keys})
    print("连板标注：缺失 %d 条（%d 只个股），拉取日K…" % (len(keys), len(codes)), flush=True)

    try:
        cache = json.load(open(KLINE_CACHE, encoding="utf-8"))
    except Exception:                                # noqa: BLE001
        cache = {}
    latest = max(dates)

    def fresh_kl(c):
        kl = cache.get(c)
        if kl and kl[-1][0] >= latest:
            return kl
        return fetch_kline(c) or kl

    fetched = 0
    with ThreadPoolExecutor(max_workers=4) as ex:
        for i, kl in enumerate(ex.map(fresh_kl, codes), 1):
            if kl:
                cache[codes[i - 1]] = kl
                fetched += 1
            if i % 25 == 0:
                print("  日K %d/%d" % (i, len(codes)), flush=True)
    json.dump(cache, open(KLINE_CACHE, "w", encoding="utf-8"), ensure_ascii=False)
    print("  日K可用: %d/%d" % (fetched, len(codes)), flush=True)

    done = 0
    for d, c in keys:
        kl = cache.get(c)
        if not kl:
            lb[d + "|" + c] = ""
            continue
        th = limit_threshold(c, names.get(c, ""))
        tag = ""
        for i in range(len(kl) - 1, -1, -1):
            if kl[i][0] == d:
                tag = calc_lb(kl, i, th)
                break
        lb[d + "|" + c] = tag
        done += 1
    raw["lb"] = lb
    json.dump(raw, open(RAW, "w", encoding="utf-8"), ensure_ascii=False)

    from collections import Counter
    cnt = Counter(lb[d + "|" + c] for d, c in keys)
    tagged = {k: v for k, v in cnt.items() if k}
    print("连板标注完成: %d 条 | 分布: %s" % (done, sorted(tagged.items(), key=lambda x: -x[1])[:8]))
    return done


def backfill_sell(dates):
    """补齐指定日期的卖出席位明细（写入 kpl_sell_cache.json，按日期增量）"""
    SELL_CACHE = "kpl_sell_cache.json"
    try:
        sells = json.load(open(SELL_CACHE, encoding="utf-8"))
    except Exception:                                # noqa: BLE001
        sells = []
    have = {r["date"] for r in sells}
    todo = [d for d in dates if d not in have]
    if not todo:
        print("卖出明细：无缺失")
        return 0
    added = 0
    for d in todo:
        rows = fetch_report("RPT_BILLBOARD_DAILYDETAILSSELL", d)
        n = 0
        for r in rows:
            if not r.get("SELL"):
                continue
            sells.append({
                "date": d, "code": r["SECURITY_CODE"],
                "seat": r.get("OPERATEDEPT_NAME", ""),
                "buy": r.get("BUY") or 0, "sell": r.get("SELL") or 0, "net": r.get("NET") or 0,
            })
            n += 1
        added += n
        print("  卖出 %s: %d 条" % (d, n), flush=True)
    json.dump(sells, open(SELL_CACHE, "w", encoding="utf-8"), ensure_ascii=False)
    print("卖出明细补齐: %d 条 | 缓存共 %d" % (added, len(sells)))
    return added


def backfill_ind():
    """补齐 kpl_ind_cache.json 中缺失的个股行业（东财 push2 f100；不可用时自动跳过）"""
    IND_CACHE = "kpl_ind_cache.json"
    raw = json.load(open(RAW, encoding="utf-8"))
    codes = sorted({k.split("|")[1] for k in raw.get("stocks", {})})
    try:
        ind = json.load(open(IND_CACHE, encoding="utf-8"))
    except Exception:                                # noqa: BLE001
        ind = {}
    miss = [c for c in codes if c not in ind]
    if not miss:
        print("行业标签：无缺失")
        return 0

    def secid(c):
        return ("1." if c[:2] in ("60", "68", "90") else "0.") + c

    def get(part):
        url = ("https://push2.eastmoney.com/api/qt/ulist.np/get?fltt=2&invt=2&secids=%s"
               "&fields=f12,f14,f100" % ",".join(secid(c) for c in part))
        req = urllib.request.Request(url, headers=UA)
        d = json.loads(urllib.request.urlopen(req, timeout=20).read().decode("utf-8"))
        return (d.get("data") or {}).get("diff") or []

    # 探活：单个批次失败则整体跳过，避免刷屏
    try:
        probe = get(miss[:2])
    except Exception:                                # noqa: BLE001
        probe = []
    if not probe:
        print("行业标签：push2 暂不可用，跳过（缺失 %d 只，不影响报表主体）" % len(miss))
        return 0

    print("行业标签：缺失 %d 只，补抓…" % len(miss), flush=True)
    got = 0
    for i in range(0, len(miss), 20):
        part = miss[i:i + 20]
        try:
            diff = probe if i == 0 else get(part)
            for it in diff:
                c = it.get("f12")
                industry = it.get("f100")
                if c and industry and industry != "-":
                    ind[c] = {"ind": industry, "name": it.get("f14") or ind.get(c, {}).get("name", "")}
                    got += 1
        except Exception:                            # noqa: BLE001
            pass
        time.sleep(0.6)
    json.dump(ind, open(IND_CACHE, "w", encoding="utf-8"), ensure_ascii=False)
    print("行业标签补齐: %d 只 | 缓存共 %d" % (got, len(ind)))
    return got


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=2,
                    help="并入 今天及前 N-1 天（默认2：今天+昨天，回填昨天次日表现）")
    ap.add_argument("--start", default=None, help="补数起始日 YYYY-MM-DD（与 --end 配合补指定空窗）")
    ap.add_argument("--end", default=None, help="补数截止日 YYYY-MM-DD（默认今天）")
    a = ap.parse_args()
    if a.start:
        s = datetime.date.fromisoformat(a.start)
        e = datetime.date.fromisoformat(a.end) if a.end else datetime.date.today()
        cand = [s + datetime.timedelta(days=i) for i in range((e - s).days + 1)]
        dates = sorted({d.strftime("%Y-%m-%d") for d in cand if d.weekday() < 5})
    else:
        today = datetime.date.today()
        cand = [(today - datetime.timedelta(days=i)) for i in range(a.days)]
        dates = sorted({d.strftime("%Y-%m-%d") for d in cand if d.weekday() < 5})
    print("目标日期:", dates, flush=True)

    ns, nb, got = merge_lhb(dates)
    print("\n并入完成: 新增个股 %d | 新增买席位 %d | 实际有数据: %s" % (ns, nb, got))
    backfill_lb(dates)
    backfill_sell(dates)
    backfill_ind()
    print("updated:", json.load(open(RAW, encoding="utf-8"))["updated"])


if __name__ == "__main__":
    sys.exit(main())
