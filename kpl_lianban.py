# -*- coding: utf-8 -*-
"""为龙虎榜个股计算「几天几板」（连板高度），结果写入 kpl_lhb_raw.json 的 lb 字段"""
import json, re, time, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor

RAW = "kpl_lhb_raw.json"
CACHE = "kpl_kline_cache.json"
LOOKBACK = 15      # 最多回溯交易日数
MAX_SPAN = 10      # 几天几板中 N 的上限（超过则认为近期无连板）

raw = json.load(open(RAW, encoding="utf-8"))
codes = sorted({r["code"] for r in raw["buys"]})
names = {}
for k, v in raw["stocks"].items():
    names.setdefault(k.split("|")[1], v.get("name", ""))


def tx_symbol(code):
    if code[:2] in ("60", "68", "90"):
        return "sh" + code
    if code[:2] in ("43", "83", "87", "92"):
        return "bj" + code
    return "sz" + code


def em_secid(code):
    if code[0] == "6" or code[:2] in ("11", "13", "18", "50", "51", "56", "58"):
        return "1." + code
    return "0." + code


def pct_series(rows):
    """[(日期, 收盘)] → [[日期, 当日涨跌幅], ...]"""
    out, prev = [], None
    for d, c in rows:
        out.append([d, (c / prev - 1) * 100 if prev else 0.0])
        prev = c
    return out


def fetch_kline_em(code):
    """东方财富前复权日K（主源，稳定性最好）"""
    url = ("https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=%s&klt=101&fqt=1&lmt=90"
           "&end=20500101&fields1=f1,f2,f3&fields2=f51,f53" % em_secid(code))
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "Referer": "https://quote.eastmoney.com/",
    })
    with urllib.request.urlopen(req, timeout=20) as r:
        d = json.loads(r.read().decode("utf-8"))
    kl = ((d.get("data") or {}).get("klines") or [])
    rows = []
    for row in kl:
        f = row.split(",")
        if len(f) < 2:
            continue
        try:
            rows.append((f[0], float(f[1])))
        except Exception:
            continue
    return pct_series(rows)


def fetch_kline_tx(code):
    """腾讯前复权日K（备源；高频请求会被 WAF 拦截）"""
    sym = tx_symbol(code)
    url = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,day,,,80,qfq" % sym
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "Referer": "https://gu.qq.com/",
    })
    with urllib.request.urlopen(req, timeout=20) as r:
        d = json.loads(r.read().decode("utf-8"))
    node = (d.get("data") or {}).get(sym) or {}
    kl = node.get("qfqday") or node.get("day") or []
    rows = []
    for row in kl:
        try:
            rows.append((row[0], float(row[2])))
        except Exception:
            continue
    return pct_series(rows)


def sina_symbol(code):
    if code[0] == "6" or code[:2] in ("11", "13", "18", "50", "51", "56", "58"):
        return "sh" + code
    if code.startswith("920") or code[:2] in ("43", "83", "87"):
        return "bj" + code
    return "sz" + code


def fetch_kline_sina(code):
    """新浪日K（不复权，第三备源；除权日涨跌幅会失真，仅在东财/腾讯都不可用时兜底）"""
    url = ("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData"
           "?symbol=%s&scale=240&ma=no&datalen=90" % sina_symbol(code))
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "Referer": "https://finance.sina.com.cn/",
    })
    with urllib.request.urlopen(req, timeout=20) as r:
        txt = r.read().decode("utf-8", "ignore")
    m = re.search(r"\[.*\]", txt, re.S)
    if not m:
        return []
    try:
        arr = json.loads(m.group(0))
    except Exception:
        return []
    rows = []
    for it in arr:
        try:
            rows.append((it["day"], float(it["close"])))
        except Exception:
            continue
    return pct_series(rows)


def fetch_kline(code):
    """东财 → 腾讯 → 新浪（前两个是前复权，优先）→ [[日期, 当日涨跌幅], ...]"""
    for fn in (fetch_kline_em, fetch_kline_tx, fetch_kline_sina):
        try:
            out = fn(code)
            if out:
                return out
        except Exception:
            pass
    return []


def limit_threshold(code, name):
    n = (name or "").upper().replace(" ", "")
    if code[:2] in ("30", "68"):
        return 19.85
    if code[:2] in ("43", "83", "87", "92"):
        return 29.85
    if "ST" in n:
        return 4.85
    return 9.85                                # 主板 / B股


def calc_lb(series, idx, th):
    """从 idx 往前回溯，返回 'N天M板' / '首板' / ''"""
    M = 0
    non = 0
    first = -1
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


# ---------- 抓取K线（带缓存） ----------
try:
    cache = json.load(open(CACHE, encoding="utf-8"))
except Exception:
    cache = {}

LASTDAY = sorted(raw["days"])[-1]
def stale(kl):
    """缓存最后一根K线早于最新交易日 → 需要重抓（保证新增交易日涨跌幅齐全）"""
    return (not kl) or (kl[-1][0] < LASTDAY)

todo = [c for c in codes if c not in cache or stale(cache.get(c))]
print("股票总数 %d，缓存可用 %d，需请求 %d（最新交易日 %s）"
      % (len(codes), len(codes) - len(todo), len(todo), LASTDAY))

if todo:
    def work(c):
        for attempt in range(3):
            try:
                time.sleep(0.12)
                return c, fetch_kline(c)
            except Exception as e:
                if attempt == 2:
                    return c, None
                time.sleep(0.6 * (attempt + 1))
    with ThreadPoolExecutor(max_workers=4) as ex:
        for i, (c, kl) in enumerate(ex.map(work, todo), 1):
            if kl:
                cache[c] = kl
            if i % 50 == 0:
                print("  已抓取 %d/%d" % (i, len(todo)))
    json.dump(cache, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False)

miss = [c for c in codes if not cache.get(c)]
print("K线获取失败:", len(miss), miss[:8])

# ---------- 失败串行补抓（腾讯接口并发高时容易限流） ----------
if miss:
    print("串行补抓 %d 只…" % len(miss))
    still = []
    for i, c in enumerate(miss, 1):
        got = False
        for attempt in range(3):
            try:
                time.sleep(0.25)
                kl = fetch_kline(c)
                if kl:
                    cache[c] = kl
                    got = True
                    break
            except Exception:
                time.sleep(1.2 * (attempt + 1))
        if not got:
            still.append(c)
        if i % 50 == 0:
            print("  补抓 %d/%d 仍失败 %d" % (i, len(miss), len(still)), flush=True)
    json.dump(cache, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False)
    print("串行补抓后仍失败:", len(still), still[:8])
    miss = still

# ---------- 逐条计算 ----------
lb = {}
stats = {"有板": 0, "无板": 0, "无数据": 0}
detail_rows = []
for r in raw["buys"]:
    key = r["date"] + "|" + r["code"]
    if key in lb:
        continue
    kl = cache.get(r["code"])
    if not kl:
        lb[key] = ""
        stats["无数据"] += 1
        continue
    th = limit_threshold(r["code"], names.get(r["code"], ""))
    tag = ""
    for i in range(len(kl) - 1, -1, -1):
        if kl[i][0] == r["date"]:
            tag = calc_lb(kl, i, th)
            break
    lb[key] = tag
    if tag:
        stats["有板"] += 1
        detail_rows.append((r["date"], r["code"], names.get(r["code"], ""), kl and "", tag))
    else:
        stats["无板"] += 1

raw["lb"] = lb
json.dump(raw, open(RAW, "w", encoding="utf-8"), ensure_ascii=False)
print("统计:", stats)

# 打印样例
from collections import Counter
cnt = Counter(v for v in lb.values() if v)
print("\n连板标签分布（TOP20）:")
for k, v in cnt.most_common(20):
    print("  %-8s %d" % (k, v))

print("\n样例（10-23 有连板标注的个股）:")
seen = set()
for k, v in lb.items():
    d, c = k.split("|")
    if v and d == "2026-10-23" and c not in seen:
        seen.add(c)
        print("  %s %s %s" % (c, names.get(c, ""), v))
        if len(seen) >= 15:
            break
