# -*- coding: utf-8 -*-
"""
抓取最近 N 个交易日的 1 分钟分时数据
主源：同花顺 60 周期线（按年一次返回，含全部历史交易日，可靠）
兜底：东方财富 trends2（按日期，可靠但只能回溯最近 5~6 个交易日）
弃用：新浪 CN_MinlineService.getMinlineData —— 实测**忽略 date 参数**，任何日期都返回同一份
      （最新交易日）数据，会把历史日期的分时错标，已移除。

输出 kpl_tick_cache.json: { "2026-10-23|002354": [[hhmm, 价格, 成交额元], ...] }

用法：
    python kpl_tick.py            # 增量：只补缺的
    python kpl_tick.py --rebuild  # 清空缓存全量重抓（数据源更换/校验修复后使用）
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

BASE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(BASE, "kpl_tick_cache.json")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
TOL = 0.02          # 分时末价与龙虎榜收盘价的允许误差（2%）


def save_cache(cache):
    """原子写盘：先写临时文件再替换，避免进程中断导致缓存文件损坏。"""
    tmp = CACHE + ".tmp"
    for i in range(4):
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(cache, f, ensure_ascii=False)
            os.replace(tmp, CACHE)
            return
        except PermissionError:
            time.sleep(2 * (i + 1))       # 文件被杀软/其他进程短暂占用 → 等待重试
    # 最终兜底：直接写主文件
    with open(CACHE, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False)


def tx_sym(code):
    """同花顺代码前缀：北交所 920 段用 hs_，老 43/83/87 用 bj_"""
    if code.startswith("920"):
        return "hs_" + code
    if code[:2] in ("43", "83", "87", "92"):
        return "bj_" + code
    return "hs_" + code


def em_secid(code):
    """东财 secid：沪市(6/5/11/13/18) = 1.xxx，深市/北交所 = 0.xxx"""
    if code[0] == "6" or code[:2] in ("11", "13", "18", "50", "51", "56", "58"):
        return "1." + code
    return "0." + code


def fetch_em_minute(code, date):
    """东财 1 分钟 kline（push2his），按指定单日返回 → [(hhmm, price, amt), ...]
    可回溯任意历史交易日，是历史分时数据的权威源（同花顺年度线仅保留最近约40日）。"""
    secid = em_secid(code)
    ymd = date.replace("-", "")
    url = ("https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=%s&klt=1&fqt=0"
           "&beg=%s&end=%s&fields1=f1,f2,f3&fields2=f51,f52,f53,f54,f55,f56,f57"
           % (secid, ymd, ymd))
    try:
        r = subprocess.run(["curl", "-s", "--compressed", "--max-time", "10", "-A", UA, url],
                           capture_output=True, timeout=15)
        d = json.loads(r.stdout.decode("utf-8", "ignore") or "{}")
    except Exception:
        return []
    kl = (d.get("data") or {}).get("klines") or []
    out = []
    for row in kl:
        f = row.split(",")
        if len(f) < 3:
            continue
        digits = "".join(ch for ch in f[0] if ch.isdigit())
        hhmm = digits[8:12] if len(digits) >= 12 else ""
        if not hhmm:
            continue
        try:
            price = float(f[2])
        except Exception:
            continue
        if price <= 0:
            continue
        # 成交额：优先 f[6]（f57 成交额），否则取最后一个数值字段
        amt = 0.0
        for idx in (6, 5, 4):
            if len(f) > idx:
                try:
                    amt = float(f[idx]); break
                except Exception:
                    pass
        out.append((hhmm, price, amt))
    return out


def fetch_trends2(code, ndays=6):
    """东财分时（按日期，可靠）：最近 ndays 个交易日 1 分钟数据 → [(time14, price, amt), ...]"""
    url = ("https://push2his.eastmoney.com/api/qt/stock/trends2/get?secid=%s&ndays=%d&iscr=0"
           "&fields1=f1,f2,f3,f4&fields2=f51,f52,f53,f56,f57" % (em_secid(code), ndays))
    try:
        r = subprocess.run(["curl", "-s", "--compressed", "--max-time", "30", "-A", UA, url],
                           capture_output=True, timeout=45)
        d = json.loads(r.stdout.decode("utf-8", "ignore") or "{}")
    except Exception:
        return []
    tr = ((d.get("data") or {}).get("trends") or [])
    out = []
    for row in tr:
        f = row.split(",")
        if len(f) < 5:
            continue
        t = f[0].replace("-", "").replace(" ", "").replace(":", "")
        try:
            price = float(f[2])
            amt = float(f[4] or 0)
        except Exception:
            continue
        if price <= 0:
            continue
        out.append((t, price, amt))
    return out


def fetch_year(code, year):
    """同花顺 1 分钟线（60 周期），按年返回 → [(time14, close, amt, vol), ...]"""
    sym = tx_sym(code)
    url = "https://d.10jqka.com.cn/v6/line/%s/60/%d.js" % (sym, year)
    try:
        r = subprocess.run(
            ["curl", "-s", "--compressed", "--max-time", "40", "-A", UA,
             "-e", "https://stockpage.10jqka.com.cn/", url],
            capture_output=True, timeout=60,
        )
        raw = r.stdout.decode("utf-8", "ignore")
    except Exception:
        return []
    if len(raw) < 200:
        return []
    m = re.search(r"\((.*)\)\s*$", raw, re.S)
    if not m:
        return []
    try:
        d = json.loads(m.group(1))
    except Exception:
        return []
    data = (d.get("data") or "") if isinstance(d, dict) else ""
    if not data:
        return []
    out = []
    for row in data.split(";"):
        f = row.split(",")
        if len(f) < 7 or len(f[0]) != 12 or not f[0].isdigit():
            continue
        try:
            vol = float(f[5] or 0)
            amt = float(f[6] or 0)
            close = float(f[4])
        except Exception:
            continue
        out.append((f[0], close, amt, vol))
    return out


def pack(rows, dayset, code, close_map):
    """把原始行整理成 {日期: [[hhmm, 价格, 成交额], ...]}，并用龙虎榜收盘价校验"""
    by = {}
    for r in rows:
        t = r[0]
        d = "%s-%s-%s" % (t[:4], t[4:6], t[6:8])
        if d not in dayset:
            continue
        by.setdefault(d, {})[t[8:12]] = [t[8:12], float(r[1]), float(r[2] or 0)]
    out, bad = {}, []
    for d, mp in by.items():
        arr = sorted(mp.values(), key=lambda x: x[0])
        if len(arr) < 30:
            continue
        exp = close_map.get(d + "|" + code)
        if exp and abs(arr[-1][1] / exp - 1) > TOL:
            bad.append((d, arr[-1][1], exp))
            continue                      # 收盘价对不上 → 数据可疑，宁可不要
        out[d] = arr
    return out, bad


def fetch_last(code):
    """同花顺当日分时（带日期）→ (YYYYMMDD, [(time14, 价格, 成交额), ...])
    年度 line 文件对当日更新滞后（收盘后约 1~3 小时才写入），last.js 是当日实时/收盘版，正好补当天。"""
    sym = tx_sym(code)
    url = "https://d.10jqka.com.cn/v6/time/%s/last.js" % sym
    try:
        r = subprocess.run(
            ["curl", "-s", "--compressed", "--max-time", "25", "-A", UA,
             "-e", "https://stockpage.10jqka.com.cn/", url],
            capture_output=True, timeout=35,
        )
        raw = r.stdout.decode("utf-8", "ignore")
    except Exception:
        return "", []
    if "(" not in raw:
        return "", []
    m = re.search(r"\((.*)\)\s*$", raw, re.S)
    if not m:
        return "", []
    try:
        d = json.loads(m.group(1))
    except Exception:
        return "", []
    node = (d.get(sym) or {}) if isinstance(d, dict) else {}
    date = str(node.get("date") or "")
    data = node.get("data") or ""
    out = []
    for row in data.split(";"):
        f = row.split(",")
        if len(f) < 3 or len(f[0]) != 4 or not f[0].isdigit():
            continue
        try:
            price = float(f[1])
            amt = float(f[2] or 0)
        except Exception:
            continue
        if price <= 0:
            continue
        out.append((date + f[0], price, amt))
    return date, out


def main():
    raw = json.load(open(os.path.join(BASE, "kpl_lhb_raw.json"), encoding="utf-8"))
    days = raw["days"]
    dayset = set(days)
    codes = sorted({r["code"] for r in raw["buys"]})
    years = sorted({int(d[:4]) for d in days})
    need = {(r["date"], r["code"]) for r in raw["buys"]}
    need_all = set(need)
    close_map = {k: float(v["close"]) for k, v in raw["stocks"].items() if v.get("close")}
    rebuild = "--rebuild" in sys.argv
    only_hist = "--only-hist" in sys.argv

    # --recent-only [N]：只补最近 N 个交易日的缺口（日更流程用，分钟级完成，不碰历史回填）
    recent_only = None
    for _i, _a in enumerate(sys.argv):
        if _a == "--recent-only":
            recent_only = 6
            if _i + 1 < len(sys.argv) and sys.argv[_i + 1].isdigit():
                recent_only = int(sys.argv[_i + 1])
    if recent_only:
        _keep = set(sorted(dayset)[-recent_only:])
        need = {(d, c) for d, c in need if d in _keep}
        print("--recent-only %d：只处理 %s 之后的缺口" % (recent_only, sorted(_keep)[0]))

    try:
        cache = {} if rebuild else json.load(open(CACHE, encoding="utf-8"))
    except Exception:
        cache = {}
    if rebuild:
        print("--rebuild：清空缓存全量重抓")

    print("交易日:", len(days), days[0], "~", days[-1], "| 股票:", len(codes),
          "| 已有缓存:", len(cache))

    # ---- 增量定位：只抓有缺口的股票（全量跑数千只要数小时，增量通常仅几十~几百只） ----
    missing_pairs = {(d, c) for d, c in need if (d + "|" + c) not in cache}
    if rebuild or not cache:
        todo = list(codes)
    else:
        # 按缺口最新日期从新到旧排序：优先补齐最近交易日的分时（报表时效优先）
        latest = {}
        for d, c in missing_pairs:
            if d > latest.get(c, ""):
                latest[c] = d
        todo = sorted(latest, key=lambda c: latest[c], reverse=True)
        if todo:
            print("增量缺口: %d 个(股×日)，涉及 %d 只股票 → 只补这些"
                  % (len(missing_pairs), len(todo)))
        else:
            print("增量检查：分时缓存已完整，无需补抓")

    stat = {"ths": 0, "em": 0, "none": 0, "bad": 0}

    # ---- Phase 0（快速通道）：优先补最近 6 个交易日的缺口（东财按日 1 分钟线，秒回）----
    # 目的：让最新几天的报表分时/竞价列尽快可用，历史大回填放慢速阶段。
    recent6 = sorted(dayset)[-6:]
    miss_recent_pairs = sorted({(d, c) for d, c in missing_pairs if d in recent6},
                               reverse=True)
    if miss_recent_pairs and not only_hist:
        # 先探活：东财当前若被封禁则跳过 Phase0，直接走同花顺主循环
        _probe_d, _probe_c = miss_recent_pairs[0]
        if fetch_em_minute(_probe_c, _probe_d):
            print("Phase0 快速补最近 %d 日缺口: %d 个(股×日)" % (len(recent6), len(miss_recent_pairs)))
            lock0 = threading.Lock()
            cnt0 = [0]
            def w0(item):
                d, c = item
                rows = fetch_em_minute(c, d)
                if len(rows) < 30:            # 限流/超时 → 退避重试一次
                    time.sleep(1.5)
                    rows = fetch_em_minute(c, d)
                if len(rows) < 30:
                    return
                time.sleep(0.12)              # 限速：避免触发东财封禁
                arr = sorted(rows, key=lambda x: x[0])
                exp = close_map.get(d + "|" + c)
                if exp and abs(arr[-1][1] / exp - 1) > TOL:
                    return
                with lock0:
                    cache[d + "|" + c] = arr
                    cnt0[0] += 1
                    if cnt0[0] % 50 == 0:
                        save_cache(cache)
                        print("  Phase0 %d/%d 缓存%d (已落盘)" % (cnt0[0], len(miss_recent_pairs), len(cache)), flush=True)
            with ThreadPoolExecutor(max_workers=3) as ex:
                list(ex.map(w0, miss_recent_pairs))
            save_cache(cache)
            print("  Phase0 完成 新增%d/%d，已落盘" % (cnt0[0], len(miss_recent_pairs)), flush=True)
            # 更新缺口清单（供后续阶段使用）
            missing_pairs = {(d, c) for d, c in missing_pairs if (d + "|" + c) not in cache}
            stat["em"] += cnt0[0]
        else:
            print("Phase0 跳过：东财接口当前不可用（探活失败）", flush=True)

    if not only_hist:
        def work(code):
            rows = []
            for y in years:
                rows += fetch_year(code, y)
                time.sleep(2.5)           # 限速：同花顺按请求频率限流，单线程慢速最稳
            src = "ths"
            if not rows:
                rows = fetch_trends2(code, 6)
                src = "em"
            if not rows:
                stat["none"] += 1
                return code, {}, src, []
            out, bad = pack(rows, dayset, code, close_map)
            stat[src] = stat.get(src, 0) + 1
            stat["bad"] += len(bad)
            return code, out, src, bad

        todo = list(codes) if rebuild or not cache else todo
        done = [0]
        with ThreadPoolExecutor(max_workers=1) as ex:
            for code, out, src, bad in ex.map(work, todo):
                done[0] += 1
                for d, arr in out.items():
                    cache[d + "|" + code] = arr
                if bad:
                    for d, got, exp in bad[:3]:
                        print("  剔除 %s %s 末价%.2f≠收盘%.2f" % (d, code, got, exp))
                if done[0] % 60 == 0:
                    print("  已抓取 %d/%d  缓存%d" % (done[0], len(todo), len(cache)), flush=True)
                    save_cache(cache)

        # ---- 串行补抓：首轮失败的（限流/超时）----
        miss = [c for c in (todo if recent_only else codes)
                if not any((d + "|" + c) in cache for d in dayset)]
        if miss:
            print("串行补抓:", len(miss))
            for n, code in enumerate(miss, 1):
                rows = []
                for y in years:
                    rows += fetch_year(code, y)
                    time.sleep(0.35)
                src = "ths"
                if not rows:
                    rows = fetch_trends2(code, 6)
                    src = "em"
                if rows:
                    out, bad = pack(rows, dayset, code, close_map)
                    for d, arr in out.items():
                        cache[d + "|" + code] = arr
                    stat[src] = stat.get(src, 0) + 1
                if n % 20 == 0:
                    print("  补抓 %d/%d 缓存%d" % (n, len(miss), len(cache)), flush=True)

        # ---- 最新交易日：同花顺 last.js 补当天（年度文件当天更新滞后） ----
        lastd = sorted(dayset)[-1]
        miss_last = sorted({c for d, c in need if d == lastd and (d + "|" + c) not in cache})
        if miss_last:
            print("最新交易日 %s 缺口 %d 只 → 同花顺 last.js" % (lastd, len(miss_last)))
            hit = 0
            for i, code in enumerate(miss_last, 1):
                d8, rows = fetch_last(code)
                if d8 == lastd.replace("-", "") and rows:
                    by = {t[8:12]: [t[8:12], p, a] for t, p, a in rows}
                    arr = sorted(by.values(), key=lambda x: x[0])
                    exp = close_map.get(lastd + "|" + code)
                    if len(arr) >= 30 and (not exp or abs(arr[-1][1] / exp - 1) <= TOL):
                        cache[lastd + "|" + code] = arr
                        hit += 1
                if i % 20 == 0:
                    print("  last.js %d/%d 命中%d" % (i, len(miss_last), hit), flush=True)
                time.sleep(0.2)
            print("  last.js 补齐 %d/%d" % (hit, len(miss_last)))

        # ---- 最近 6 个交易日：东财 trends2 兜底 ----
        # 同花顺年度文件对当日（及个别近几日）数据更新滞后，收盘后约 2 小时内常缺当天；
        # 东财 trends2 按日期返回、只覆盖最近 6 个交易日，正好补这个窗口。
        recent = sorted(dayset)[-6:]
        miss_recent = sorted({c for d, c in need if d in recent and (d + "|" + c) not in cache})
        if miss_recent:
            print("最近 %d 日缺口 %d 只 → 东财 trends2 兜底" % (len(recent), len(miss_recent)))
            for i, code in enumerate(miss_recent, 1):
                rows = fetch_trends2(code, 6)
                if rows:
                    out, bad = pack(rows, dayset, code, close_map)
                    for d, arr in out.items():
                        cache[d + "|" + code] = arr
                if i % 20 == 0:
                    print("  兜底 %d/%d 缓存%d" % (i, len(miss_recent), len(cache)), flush=True)
                time.sleep(0.3)

    # ---- 历史 1 分钟：东财 kline klt=1（按指定日期，覆盖任意历史日）----
    # 同花顺年度线仅保留最近约40日，故 2026 上半年等较老区间需用东财补齐。
    # 限速：并发 3 + 每 300 条增量落盘，避免再次触发东财封禁且中断可续。
    miss_hist = sorted({(d, c) for d, c in need if (d + "|" + c) not in cache})
    if miss_hist and recent_only:
        print("历史回填已跳过（--recent-only 模式，剩余 %d 个股日留待后台补齐）" % len(miss_hist))
        miss_hist = []
    if miss_hist:
        print("东财 kline klt=1 补历史分时:", len(miss_hist))
        lock = threading.Lock()
        cnt = [0]
        def wem(item):
            d, c = item
            rows = fetch_em_minute(c, d)
            if len(rows) < 30:
                return
            arr = sorted(rows, key=lambda x: x[0])
            exp = close_map.get(d + "|" + c)
            if exp and abs(arr[-1][1] / exp - 1) > TOL:
                return
            with lock:
                cache[d + "|" + c] = arr
                cnt[0] += 1
                if cnt[0] % 300 == 0:
                    save_cache(cache)
                    print("  历史补抓 %d/%d 缓存%d (增量保存)" % (cnt[0], len(miss_hist), len(cache)), flush=True)
        with ThreadPoolExecutor(max_workers=3) as ex:
            list(ex.map(wem, miss_hist))
        print("  历史补抓结束 新增%d/%d" % (cnt[0], len(miss_hist)), flush=True)

    # ---- 只保留当前统计窗口内、且确实上榜的（日期×股票）键：分时只用于上榜日详情页 ----
    need_keys = {d + "|" + c for d, c in need_all}
    before = len(cache)
    cache = {k: v for k, v in cache.items() if k.split("|")[0] in dayset and k in need_keys}
    print("缓存精简：%d → %d 条（仅保留上榜日）" % (before, len(cache)))
    save_cache(cache)

    left = sorted(k for k in (d + "|" + c for d, c in need_all) if k not in cache)
    print("\n分时缓存:", len(cache), "条 | 缺日期对:", len(left),
          "| 来源统计:", stat)
    if left:
        print("缺样例:", left[:12])

    # ---- 一致性复核 ----
    chk_bad = []
    for k, v in cache.items():
        d, code = k.split("|")
        exp = close_map.get(k)
        if exp and v and abs(float(v[-1][1]) / exp - 1) > TOL:
            chk_bad.append((k, v[-1][1], exp))
    print("收盘价复核：不一致 %d 条" % len(chk_bad), chk_bad[:5])


if __name__ == "__main__":
    main()
