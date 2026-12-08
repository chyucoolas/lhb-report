# -*- coding: utf-8 -*-
"""开盘啦（KaipanLa）数据接口客户端 —— 免登录版

用途：为「龙虎榜游资席位追踪」报表补充开盘啦独有字段
    - 个股涨停原因 / 题材主题（比东财上榜原因更贴近市场说法）
    - 封单额、首次封板时间、连板描述（晋级打分的关键输入）
    - 涨停板块梯队（当日哪些题材在发酵）
    - 市场情绪（涨停/跌停家数、封板率、综合强度、连板率）

已验证可用的接口（2026-11-02 实测）：
    实时/当日  POST https://apphwhq.longhuvip.com/w1/api/index.php
               a=GetPlateInfo_w38  c=DailyLimitResumption   → 涨停原因板块 + 个股明细
    当日情绪  POST https://apphq.longhuvip.com/w1/api/index.php
               c=Index  a=GetInfo  View=2,4,5,7,10           → 大盘/情绪面板
    历史      POST https://apphis.longhuvip.com/w1/api/index.php
               a=HisZhangFuDetail   c=HisHomeDingPan         → 历史市场概况
               a=DailyLimitPerformance c=HisHomeDingPan      → 历史连板梯队（含题材）

要点（踩过的坑）：
    1. 必须走 Android UA + Host 头，参数 PhoneOSNew=1 / apiv=w42 / VerSion=5.21.0.2
    2. 必须绕过本机代理（ProxyHandler({})），否则部分子域会连不上
    3. 当日数据在 apphis（历史库）里尚未落库，要取今天得用 apphwhq
    4. 涨停原因板块接口忽略 Day 参数，只给最新一个交易日 → 历史需用 tushare 或本地留存

字段位置（GetPlateInfo_w38 → list[].StockList[]，19 列，实测推断）：
    [0] 代码  [1] 名称  [4] 涨跌幅%  [7] ?  [8] 成交额(元)
    [9] 连板描述(首板/N连板)  [10] 连板次数  [11] 概念标签
    [12] 封单额(元)  [13] 主力净额(元)  [14] 首次封板时间(距 9:30 的分钟数)
    [15] 总市值(元)  [16] 涨停原因(简)  [17] 涨停原因(详)
    [18] 是否首板(0/1)
"""
import json
import os
import time
import urllib.parse
import urllib.request
import uuid

UA = "Dalvik/2.1.0 (Linux; U; Android 9; SHARK PRS-A0 Build/PQ3A.190605.01141736)"
HOST_HQ = "apphwhq.longhuvip.com"     # 行情/实时（板块、涨停原因）
HOST_PUB = "apphq.longhuvip.com"      # 大盘情绪
HOST_HIS = "apphis.longhuvip.com"     # 历史库

BASE = "https://%s/w1/api/index.php"
HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "kaipanla_cache.json")

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # 关键：不走系统代理


def _post(host, data, timeout=20, retry=2):
    d = {"apiv": "w42", "PhoneOSNew": "1", "VerSion": "5.21.0.2",
         "DeviceID": str(uuid.uuid4())}
    d.update(data)
    body = urllib.parse.urlencode(d).encode()
    last = None
    for i in range(retry + 1):
        try:
            req = urllib.request.Request(
                BASE % host, data=body,
                headers={"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                         "User-Agent": UA, "Host": host, "Connection": "Keep-Alive"})
            with _OPENER.open(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8", "ignore"))
        except Exception as e:                                     # noqa: BLE001
            last = e
            time.sleep(1.0 + i)
    raise RuntimeError("开盘啦请求失败 %s: %s" % (host, last))


# ---------------------------------------------------------------- 涨停原因板块
def _seal_time(raw):
    """首次封板时间：距 9:30 的分钟数（24.6 → 09:54）"""
    try:
        m = float(raw)
    except (TypeError, ValueError):
        return ""
    if m <= 0 or m > 400:
        return ""
    total = 9 * 60 + 30 + m
    return "%02d:%02d" % (total // 60, int(total % 60))


def fetch_limit_up_board(day=None, timeout=20):
    """当日涨停原因板块（含每只涨停股的题材/封单/封板时间）

    返回 {"date":..., "nums":{...}, "sectors":[{code,name,count,stocks:[...]}]}
    """
    data = {"a": "GetPlateInfo_w38", "st": "100", "c": "DailyLimitResumption", "Index": "0"}
    if day:
        data["Day"] = day
    j = _post(HOST_HQ, data, timeout=timeout)
    if str(j.get("errcode")) != "0":
        raise RuntimeError("GetPlateInfo_w38 errcode=%s" % j.get("errcode"))

    sectors = []
    for s in j.get("list", []):
        stocks = []
        for x in s.get("StockList", []):
            if len(x) < 19:
                continue
            stocks.append({
                "code": x[0],
                "name": x[1],
                "pct": x[4],
                "amount": x[8] or 0,
                "board": x[9] or "",
                "board_n": x[10] or 1,
                "concepts": x[11] or "",
                "seal_amount": x[12] or 0,
                "main_net": x[13] or 0,
                "seal_time": _seal_time(x[14]),
                "mcap": x[15] or 0,
                "reason": x[16] or "",
                "reason_detail": (x[17] or "").replace("\r\n", " ")[:200],
                "is_first": x[18],
            })
        sectors.append({"code": s.get("ZSCode", ""), "name": s.get("ZSName", ""),
                        "count": s.get("num", len(stocks)), "stocks": stocks})
    return {"date": j.get("date"), "nums": j.get("nums", {}), "sectors": sectors}


def reason_map(board):
    """{股票代码: 涨停原因信息} 便于按代码回填报表"""
    out = {}
    for s in board["sectors"]:
        for st in s["stocks"]:
            st["sector"] = s["name"]
            out[st["code"]] = st
    return out


# ---------------------------------------------------------------- 市场情绪
def fetch_market_live(timeout=15):
    """实时大盘情绪：涨停/跌停、封板率、上涨下跌家数、综合强度"""
    j = _post(HOST_PUB, {"c": "Index", "a": "GetInfo", "View": "2,4,5,7,10"}, timeout=timeout)
    d = j.get("DaBanList", {}) or {}
    return {
        "涨停": d.get("tZhangTing"), "昨日涨停": d.get("lZhangTing"),
        "封板率": d.get("tFengBan"), "昨日封板率": d.get("lFengBan"),
        "跌停": d.get("tDieTing"), "上涨家数": d.get("SZJS"), "下跌家数": d.get("XDJS"),
        "综合强度": d.get("ZHQD"), "昨日涨停今表现": d.get("ZRZTJ"),
        "昨日连板今表现": d.get("ZRLBJ"),
        "板块": (j.get("BaceFaceList") or [])[:8],
    }


def fetch_market_hist(day, timeout=15):
    """历史市场概况（收盘后可用；当日数据 apphis 尚未落库时会返回空）"""
    j = _post(HOST_HIS, {"a": "HisZhangFuDetail", "c": "HisHomeDingPan", "Day": day}, timeout=timeout)
    info = j.get("info") or {}
    if not info:
        return None
    return {"date": j.get("date", day),
            "涨停": _int(info.get("ZT")), "实际涨停": _int(info.get("SJZT")),
            "跌停": _int(info.get("DT")), "上涨家数": _int(info.get("SZJS")),
            "下跌家数": _int(info.get("XDJS")), "平盘家数": _int(info.get("0"))}


def fetch_ladder(day, board_n, timeout=15):
    """历史连板梯队：board_n 连板的股票列表 [code, name, ?, '', ts, 题材]"""
    j = _post(HOST_HIS, {"a": "DailyLimitPerformance", "c": "HisHomeDingPan", "Day": day,
                         "Order": "0", "st": "2000", "Index": "0",
                         "PidType": str(board_n), "Type": "4"}, timeout=timeout)
    if str(j.get("errcode")) != "0":
        return []
    info = j.get("info") or [[]]
    rows = info[0] if info else []
    return [{"code": r[0], "name": r[1], "theme": r[5] if len(r) > 5 else ""}
            for r in rows if len(r) >= 2]


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- 本地缓存
def load_cache():
    try:
        with open(CACHE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:                                              # noqa: BLE001
        return {}


def save_cache(cache):
    tmp = CACHE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False)
    for _ in range(5):
        try:
            os.replace(tmp, CACHE)
            return
        except PermissionError:
            time.sleep(0.5)


def snapshot(day=None):
    """抓一次当日快照并落缓存，返回 (date, board, reasons)"""
    board = fetch_limit_up_board(day)
    day = board.get("date") or day
    cache = load_cache()
    cache[day] = {"nums": board["nums"],
                  "sectors": [{"name": s["name"], "count": s["count"],
                               "stocks": [x["code"] for x in s["stocks"]]} for s in board["sectors"]],
                  "stocks": reason_map(board)}
    save_cache(cache)
    return day, board, cache[day]["stocks"]


def backfill_history(max_level=8, workers=2, min_gap=0.25):
    """用历史连板梯队接口回填每日涨停股的题材（GetPlateInfo 不支持历史，只有这条路）

    只写 reason/sector 两个字段；已有当日实时快照的股票不覆盖。
    """
    import threading
    from concurrent.futures import ThreadPoolExecutor

    cache = load_cache()
    try:
        raw = json.load(open(os.path.join(HERE, "kpl_lhb_raw.json"), encoding="utf-8"))
    except Exception:                                              # noqa: BLE001
        print("[KPL-FAIL] 找不到 kpl_lhb_raw.json")
        return
    alldays = raw["days"]
    todo = [d for d in alldays if not (cache.get(d) or {}).get("hist")]
    print("历史回填: %d 天待补 / 共 %d 天" % (len(todo), len(alldays)), flush=True)

    lock = threading.Lock()
    done = [0]
    added = [0]

    def work(day):
        pairs = []
        for n in range(1, max_level + 1):
            try:
                rows = fetch_ladder(day, n)
            except Exception:                                      # noqa: BLE001
                rows = []
            for r in rows:
                if r.get("theme"):
                    pairs.append((r["code"], r["theme"]))
            time.sleep(min_gap)
            if not rows and n <= 2:
                break                      # 连首板都没有，说明当天无数据
        with lock:
            rec = cache.setdefault(day, {"nums": {}, "sectors": [], "stocks": {}})
            st = rec.setdefault("stocks", {})
            for code, theme in pairs:
                cur = st.get(code) or {}
                if cur.get("seal_amount"):        # 实时快照的完整记录，别覆盖
                    continue
                st[code] = {"reason": theme, "sector": theme,
                            "seal_amount": 0, "seal_time": "", "mcap": 0,
                            "board": "", "amount": 0}
            rec["hist"] = True
            done[0] += 1
            added[0] += len(pairs)
            if done[0] % 10 == 0:
                save_cache(cache)
                print("  回填 %d/%d 天，累计题材 %d 条" % (done[0], len(todo), added[0]), flush=True)

    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(work, todo))
    save_cache(cache)
    print("[KPL-BACKFILL-OK] 完成 %d 天，写入题材 %d 条" % (done[0], added[0]), flush=True)


if __name__ == "__main__":
    import sys

    if "--backfill" in sys.argv:
        w = 2
        for i, a in enumerate(sys.argv):
            if a == "--workers" and i + 1 < len(sys.argv):
                w = int(sys.argv[i + 1])
        backfill_history(workers=w)
        sys.exit(0)

    quiet = "--quiet" in sys.argv
    day, board, reasons = snapshot()
    nums = board["nums"]
    if quiet:
        firsts = sum(1 for x in reasons.values() if str(x["is_first"]) == "1")
        print("[KPL-OK] %s 涨停%s 题材板块%d 个股%d 首板%d"
              % (day, nums.get("ZT"), len(board["sectors"]), len(reasons), firsts))
    else:
        print("=== 开盘啦 %s ===" % day)
        print("涨停 %s | 跌停 %s | 上涨 %s | 下跌 %s | 涨跌比 %s"
              % (nums.get("ZT"), nums.get("DT"), nums.get("SZJS"), nums.get("XDJS"), nums.get("ZBL")))
        print("\n--- 涨停题材板块 TOP12 ---")
        for s in sorted(board["sectors"], key=lambda x: -x["count"])[:12]:
            print("  %-10s %2d 只   %s" % (s["name"], s["count"],
                                           "、".join(x["name"] for x in s["stocks"][:5])))

        firsts = [x for x in reasons.values() if str(x["is_first"]) == "1"]
        firsts.sort(key=lambda x: -x["seal_amount"])
        print("\n--- 首板封单最大 TOP15（封单/封板时间/原因）---")
        for x in firsts[:15]:
            print("  %s %-6s 封单%6.2f亿  %s  %-8s  %s"
                  % (x["code"], x["name"], x["seal_amount"] / 1e8, x["seal_time"],
                     x["sector"], x["reason"][:18]))
        print("\n合计涨停股 %d 只，其中首板 %d 只，缓存已写入 %s"
              % (len(reasons), len(firsts), os.path.basename(CACHE)))
