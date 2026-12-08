# -*- coding: utf-8 -*-
"""汇总龙虎榜游资席位（任意交易日窗口），生成HTML报告

数据窗口由 kpl_lhb_raw.json 的 days 决定 —— 用 kpl_lhb_collect.py --days N / --start 指定。
"""
import json
import io
import os
import time

raw = json.load(open("kpl_lhb_raw.json", encoding="utf-8"))
DAYS = raw["days"]
stock_info = {tuple(k.split("|")): v for k, v in raw["stocks"].items()}
lb_map = raw.get("lb", {})          # "日期|代码" -> "3天3板"
IND = {}
if os.path.exists("kpl_ind_cache.json"):
    try:
        IND = json.load(open("kpl_ind_cache.json", encoding="utf-8"))
    except Exception:
        IND = {}
buys = raw["buys"]

# ---------- 过滤规则 ----------
def base_exclude(name):
    if "机构专用" in name: return "机构"
    if "股通专用" in name: return "北向"
    for kw in ("拉萨", "山南", "昌都", "达孜"):
        if "东方财富证券" in name and kw in name: return "拉萨天团"
    return None

QUANT_KWS = [
    "高盛", "摩根", "瑞银", "野村", "巴克莱",
    "国泰海通证券股份有限公司总部", "国泰海通证券股份有限公司上海分公司",
    "国泰君安证券股份有限公司总部", "国泰君安证券股份有限公司上海分公司",
    "中信证券股份有限公司上海分公司", "中信证券股份有限公司北京总部",
    "中国国际金融", "华泰证券股份有限公司总部",
    "华鑫证券有限责任公司上海分公司", "华鑫证券有限责任公司上海陆家嘴",
    "华鑫证券有限责任公司成都交子大道", "华宝证券", "交易单元",
]
# 同一营业部不同名称写法合并
SEAT_MERGE = {
    "国泰海通证券股份有限公司长宁区江苏路": "国泰海通证券股份有限公司上海长宁区江苏路",
    "国泰海通证券股份有限公司重庆民生路": "国泰海通证券股份有限公司重庆民生路",
}
# 市场公认游资/帮派别称（依据公开报道整理，未经官方证实）
ALIAS = {
    "国泰海通证券股份有限公司上海长宁区江苏路证券营业部": "章盟主",
    "国泰海通证券股份有限公司南京太平南路证券营业部": "作手新一",
    "开源证券股份有限公司西安西大街证券营业部": "方新侠",
    "国新证券股份有限公司北京分公司": "陈小群",
    "国新证券股份有限公司北京中关村大街证券营业部": "北京系·陈小群协同",
    "国泰海通证券股份有限公司北京知春路证券营业部": "北京系游资",
    "国泰海通证券股份有限公司北京德外大街证券营业部": "北京系游资",
    "东方证券股份有限公司上海松江区沪亭北路证券营业部": "温州帮",
    "国泰海通证券股份有限公司常州健身路证券营业部": "温州帮",
    "平安证券股份有限公司浙江分公司": "温州帮",
    "国泰海通证券股份有限公司成都天府大道证券营业部": "成都系",
    "东莞证券股份有限公司南京分公司": "玉兰路",
    "东亚前海证券有限责任公司上海分公司": "思明南路",
    "东亚前海证券有限责任公司苏州分公司": "苏州打板游资",
    "国盛证券股份有限公司宁波桑田路证券营业部": "宁波桑田路",
    "国泰海通证券股份有限公司湛江万豪世家证券营业部": "湛江系",
    "国信证券股份有限公司深圳泰然九路证券营业部": "泰然九路(老敢死队)",
    "国信证券股份有限公司浙江互联网分公司": "国信浙互(线上通道)",
    "国信证券股份有限公司深圳互联网分公司": "国信深互(线上通道)",
    "国信证券股份有限公司深圳红岭中路证券营业部": "红岭中路(老牌活跃)",
    "东方证券股份有限公司杭州龙井路证券营业部": "杭州龙井路(题材先手)",
    "浙商证券股份有限公司杭州五星路证券营业部": "杭州五星路(短线)",
    "平安证券股份有限公司绍兴解放大道证券营业部": "绍兴解放大道",
    "平安证券股份有限公司嘉兴中环南路证券营业部": "嘉兴中环南路",
    "国泰海通证券股份有限公司连云港巨龙南路证券营业部": "连云港巨龙南路(连板)",
    "国泰海通证券股份有限公司上海自贸试验区第二分公司": "上海自贸区二分",
}

def seat_key(name):
    return name.replace("证券营业部", "").replace("营业部", "")

def mk_of(code):
    if code[:2] in ("60", "68", "90"): return "SH"
    if code[:2] in ("43", "83", "87", "92"): return "BJ"
    return "SZ"

def seat_short(disp):
    """个股榜里展示用的席位短名：有游资别称优先，否则把券商全称中的冗余字去掉"""
    a = ALIAS.get(disp, "")
    if a: return a
    s = disp
    for w in ("证券股份有限公司", "证券有限责任公司", "股份有限公司", "有限责任公司",
              "有限公司", "证券营业部", "营业部"):
        s = s.replace(w, "")
    return s[:18]

# ---------- 聚合 ----------
groups = {}
stock_rows = {}          # (日期,代码) -> [(席位key, 买入额, 净买额)]
# 上榜原因全文去重（10万+条记录里大量重复，索引化可大幅压缩HTML体积）
REASONS, _REASON_MAP = [], {}
def reason_id(t):
    t = t or ""
    i = _REASON_MAP.get(t)
    if i is None:
        i = len(REASONS)
        _REASON_MAP[t] = i
        REASONS.append(t)
    return i
CODE_NAME = {}           # 代码->名称 全局映射（记录里不再重复存名称）
for r in buys:
    name = r["seat"]
    why = base_exclude(name)
    if why: continue
    if any(k in name for k in QUANT_KWS): continue
    k = seat_key(name)
    k = SEAT_MERGE.get(k, k)
    g = groups.setdefault(k, {"names": set(), "recs": []})
    g["names"].add(name)
    g["recs"].append(r)
    stock_rows.setdefault((r["date"], r["code"]), []).append((k, r["buy"], r["net"]))

DISP = {k: max(g["names"], key=len) for k, g in groups.items()}

# ---------- 席位"时点"胜率：截止某日前该席位的胜率（避免未来函数） ----------
from bisect import bisect_left
SEAT_HIST = {}
for k, g in groups.items():
    pts = sorted(((r["date"], (stock_info.get((r["date"], r["code"]), {}) or {}).get("d1"))
                  for r in g["recs"]), key=lambda t: t[0])
    ds, cum, wsum = [], [], 0
    for d, d1 in pts:
        if d1 is None:
            continue
        ds.append(d)
        if d1 > 0:
            wsum += 1
        cum.append(wsum)
    SEAT_HIST[k] = (ds, cum)

def seat_wr(k, date, min_n=2):
    """席位在 date 之前的历史胜率(%)；已知样本 < min_n 返回 None"""
    ds, cum = SEAT_HIST.get(k, ((), ()))
    i = bisect_left(ds, date)
    if i < min_n:
        return None
    return cum[i - 1] / i * 100

def auction_stats(date, code, chg):
    """集合竞价（9:20-9:26）近似分析：首根分钟即 9:25 竞价成交结果。
    返回 [高开%, 竞价/首分钟量占全天%, 9:30后首分钟方向]"""
    a = TICKC.get(date + "|" + code)
    if not a or len(a) < 10 or chg is None:
        return None
    p0 = a[0][1]
    if not p0:
        return None
    prevc = p0 / (1 + float(chg) / 100.0)
    o = (p0 / prevc - 1) * 100
    amt0 = float(a[0][2] or 0)
    tot = sum(float(x[2] or 0) for x in a)
    if tot <= 0:
        return None
    share = amt0 / tot * 100
    d = 0
    if len(a) > 1 and a[1][1]:
        d = 1 if a[1][1] > a[0][1] else (-1 if a[1][1] < a[0][1] else 0)
    return [round(o, 2), round(share, 1), d]

seats = []
for k, g in groups.items():
    days = sorted({r["date"] for r in g["recs"]})
    # 注意：不再在这里按“上榜>=3天”过滤——区间筛选放到前端做，
    # 这里把全部席位都注入（含上榜 1~2 天的），由 JS 按所选区间重新计算天数/胜率。
    disp = max(g["names"], key=len)
    recs = []
    buy_sum = net_sum = 0.0
    d1s = []
    win = lose = 0
    for r in g["recs"]:
        info = stock_info.get((r["date"], r["code"]), {})
        d1 = info.get("d1")
        chg = info.get("chg")
        code = r["code"]
        mk = mk_of(code)
        recs.append({
            "date": r["date"], "code": code,
            "buy": r["buy"], "net": r["net"], "chg": chg, "d1": d1,
            "e": reason_id(info.get("explain", "")),
            "lb": lb_map.get(r["date"] + "|" + code, ""),
        })
        CODE_NAME[code] = info.get("name", "") or CODE_NAME.get(code, "")
        buy_sum += r["buy"]; net_sum += r["net"]
        if d1 is not None:
            d1s.append(d1)
            if d1 > 0: win += 1
            elif d1 < 0: lose += 1
    recs.sort(key=lambda x: x["date"], reverse=True)
    avg_d1 = sum(d1s) / len(d1s) if d1s else None
    seats.append({
        "seat": disp, "alias": ALIAS.get(disp, ""), "days": len(days),
        "buy": buy_sum, "net": net_sum,
        "n_stocks": len({(r["code"]) for r in recs}),
        "win": win, "lose": lose,
        "win_rate": win / (win + lose) if (win + lose) else None,
        "avg_d1": avg_d1, "recs": recs,
    })

seats.sort(key=lambda x: (-x["days"], -x["buy"]))
print("席位数量:", len(seats))

# ---------- 个股龙虎榜（按交易日聚合，用于「龙虎榜」视图） ----------
# 席位索引表：同一营业部只存一次名字，记录里存索引（压缩HTML体积）
SEAT_NAMES = []
SEAT_MAP = {}
def seat_id(name):
    i = SEAT_MAP.get(name)
    if i is None:
        i = len(SEAT_NAMES)
        SEAT_MAP[name] = i
        SEAT_NAMES.append({"n": name, "a": ALIAS.get(name, "")})
    return i

sells_all = []
if os.path.exists("kpl_sell_cache.json"):
    try:
        sells_all = json.load(open("kpl_sell_cache.json", encoding="utf-8"))
    except Exception:
        sells_all = []
QUOTES = {}
def _num(x):
    try:
        return float(x)
    except Exception:                                # noqa: BLE001
        return None
if os.path.exists("kpl_quote_cache.json"):
    try:
        q = json.load(open("kpl_quote_cache.json", encoding="utf-8"))
        for c, v in q.items():
            if not isinstance(v, dict):
                continue
            mc = _num(v.get("mcap"))
            QUOTES[c] = [_num(v.get("price")), _num(v.get("pct")), _num(v.get("turn")),
                         round(mc / 1e8, 2) if mc else None]
    except Exception:                                # noqa: BLE001
        QUOTES = {}

buy_by, sell_by = {}, {}
for r in buys:
    buy_by.setdefault((r["date"], r["code"]), []).append(r)
for r in sells_all:
    sell_by.setdefault((r["date"], r["code"]), []).append(r)

def pack(rows, key):
    rows = sorted(rows, key=lambda x: -(x.get(key) or 0))
    return [[seat_id(r["seat"]), int(r.get("buy") or 0), int(r.get("sell") or 0)] for r in rows]

board = {}
for (date, code), info in stock_info.items():
    items, seen = [], set()
    for k, buy, net in sorted(stock_rows.get((date, code), []), key=lambda x: -x[1]):
        disp = DISP.get(k, k)
        if disp in seen: continue
        seen.add(disp)
        items.append({"s": seat_short(disp), "a": ALIAS.get(disp, ""),
                      "b": round(buy), "n": round(net)})
    # 游资胜率分：按买入额加权的席位时点胜率
    _tw = _twAmt = 0.0
    for k, buy, net in stock_rows.get((date, code), []):
        _wr = seat_wr(k, date)
        if _wr is not None and buy:
            _tw += buy * _wr
            _twAmt += buy
    wr_score = round(_tw / _twAmt, 1) if _twAmt else None
    q = QUOTES.get(code)
    mc = q[3] if q else None                     # 流通市值(亿, 当前快照)
    net_v = info.get("net") or 0
    cs = round(net_v / (mc * 1e8) * 100, 2) if mc else None   # 资金承接: 净买入/流通市值 %
    board.setdefault(date, []).append({
        "code": code, "mk": mk_of(code), "name": info.get("name", ""),
        "chg": info.get("chg"), "d1": info.get("d1"),
        "net": info.get("net"), "close": info.get("close"),
        "e": reason_id(info.get("explain", "")),
        "lb": lb_map.get(date + "|" + code, ""),
        "ind": (IND.get(code) or {}).get("ind", ""),
        "wr": wr_score, "mc": mc, "cs": cs,
        "seats": items,
        "bl": pack(buy_by.get((date, code), []), "buy"),     # 买入营业部（全部席位，含机构/股通）
        "sl": pack(sell_by.get((date, code), []), "sell"),   # 卖出营业部
    })
# ---------- 分时数据：价格走势 + 营业部进出位置标记 ----------
TICKC = {}
if os.path.exists("kpl_tick_cache.json"):
    try:
        TICKC = json.load(open("kpl_tick_cache.json", encoding="utf-8"))
    except Exception:
        TICKC = {}


def build_tick(date, code, chg, bl, sl):
    """把当日 1 分钟数据压成价格串，并把买卖营业部定位到大额成交分钟"""
    a = TICKC.get(date + "|" + code)
    if not a or len(a) < 30:
        return None
    pc = [int(round(x[1] * 100)) for x in a]
    amt = [float(x[2] or 0) for x in a]
    n = len(pc)
    dirs = []
    for i in range(n):
        prev = pc[i - 1] if i else pc[0]
        dirs.append(1 if pc[i] > prev else (-1 if pc[i] < prev else 0))
    used, marks = set(), []
    for side, rows in ((0, bl), (1, sl)):
        sgn = 1 if side == 0 else -1
        cand = sorted(((amt[i] * (1.0 if dirs[i] == sgn else (0.35 if dirs[i] == 0 else 0.10)), i)
                       for i in range(n)), reverse=True)
        for si, row in enumerate(rows[:5]):
            val = row[1] if side == 0 else row[2]
            if not val:
                continue
            pick = None
            # 优先大额成交分钟，同时尽量与其他标记拉开时间间隔（避免全挤在开盘几分钟）
            for gap in (10, 5, 0):
                for w, i in cand:
                    if i in used or w <= 0:
                        continue
                    if gap and any(abs(i - u) < gap for u in used):
                        continue
                    pick = i
                    break
                if pick is not None:
                    break
            if pick is None:
                continue
            used.add(pick)
            marks.append([pick, pc[pick], side, si])
    if not marks:
        return None
    # 昨收：由当日涨跌幅反推（用于分时轴 ±10%/20%/30%）
    prevc = pc[0]
    try:
        if chg not in (None, 0):
            prevc = int(round(pc[-1] / (1 + float(chg) / 100.0)))
    except Exception:
        pass
    deltas = [pc[0]] + [pc[i] - pc[i - 1] for i in range(1, n)]
    return {"p": ",".join(map(str, deltas)), "m": marks, "pc": prevc,
            "hi": max(pc), "lo": min(pc)}


_tk_hit = 0
for d, arr in board.items():
    for it in arr:
        tk = build_tick(d, it["code"], it.get("chg"), it.get("bl") or [], it.get("sl") or [])
        if tk:
            it["tk"] = tk
            _tk_hit += 1
print("分时标记:", _tk_hit, "/", sum(len(v) for v in board.values()))

# ---------- 开盘啦：涨停原因 / 题材板块 / 封单额 / 封板时间 ----------
KPL, KPDAY = {}, {}
if os.path.exists("kaipanla_cache.json"):
    try:
        _kr = json.load(open("kaipanla_cache.json", encoding="utf-8"))
        for _d, _v in _kr.items():
            KPDAY[_d] = _v
            for _c, _s in (_v.get("stocks") or {}).items():
                KPL[(_d, _c)] = _s
    except Exception as _e:
        print("开盘啦缓存读取失败:", _e)
print("开盘啦缓存:", len(KPL), "个(股×日) /", len(KPDAY), "个交易日")


def seal_score(ks, kv, kt):
    """封单强度分：封单额÷流通市值(60%) + 首次封板时间早晚(40%)
    ks=封单额(万元) kv=流通市值(亿元) kt=首次封板时间 HH:MM"""
    r = max(0.0, (ks / 1e4) / kv) if (ks and kv and kv > 0) else 0.0   # 封单亿 / 市值亿
    s1 = (min(r / 0.08, 1.0) ** 0.7) * 100            # 封单达流通市值 8% 视为极强，开方平滑
    if not kt or ":" not in kt:
        return s1 * 0.6
    try:
        hh, mm = kt.split(":")
        mins = int(hh) * 60 + int(mm)
    except ValueError:
        return s1 * 0.6
    s2 = max(0.0, min(1.0, (660 - mins) / 90.0)) * 100   # 11:00 之后封板记 0
    return s1 * 0.6 + s2 * 0.4


# ---------- 集合竞价 + 当日热点题材 + 综合评分（含首板次日可操作打分） ----------
_aq_hit = 0
_kp_hit = 0
for d, arr in board.items():
    # 竞价（有分时数据的个股）
    for it in arr:
        it["jq"] = auction_stats(d, it["code"], it.get("chg"))
        if it["jq"]:
            _aq_hit += 1
        # 开盘啦字段：涨停原因 kr / 板块 kz / 封单额(万) ks / 封板时间 kt / 成交额(万) ka
        kp = KPL.get((d, it["code"]))
        if kp:
            it["kr"] = (kp.get("reason") or "")[:12]
            it["kz"] = kp.get("sector") or ""
            it["ks"] = round((kp.get("seal_amount") or 0) / 1e4)      # 封单额(万元)
            it["kt"] = kp.get("seal_time") or ""
            it["kv"] = round((kp.get("mcap") or 0) / 1e8, 2)          # 流通市值(亿元)
            _kp_hit += 1
    # 当日热点题材：优先用开盘啦全市场题材板块排行，缺数据时退回按上榜个股行业聚合
    hot, hot_name = {}, {}
    _secs = (KPDAY.get(d) or {}).get("sectors") or []
    if _secs:
        for i, s in enumerate(sorted(_secs, key=lambda x: -x.get("count", 0))[:8]):
            hot_name[s["name"]] = [i + 1, s.get("count", 0)]
    if not hot_name:
        cnt = {}
        for it in arr:
            key = it.get("kz") or it.get("ind")
            if key:
                cnt[key] = cnt.get(key, 0) + 1
        hot = {name: [i + 1, n] for i, (name, n) in enumerate(
            sorted(cnt.items(), key=lambda kv: -kv[1])[:3])}
    # 综合评分：有开盘啦数据时加入封单强度（30/20/15/15/20），否则沿用原 4 因子
    nets = sorted((it.get("net") or 0) for it in arr)
    n_nets = len(nets)
    day_has_seal = any(it.get("ks") for it in arr)      # 当天有封单数据则全用 5 因子，保证同日可比
    for it in arr:
        if hot_name and it.get("kz") in hot_name:
            it["hot"] = hot_name[it["kz"]]
            it["hotn"] = it["kz"]
        else:
            it["hot"] = hot.get(it.get("kz") or it.get("ind"))
        wr = it.get("wr") if it.get("wr") is not None else 50.0
        cs = it.get("cs") or 0
        cs_s = min(max(cs, 0.0), 10.0) / 10.0 * 100          # 承接 0~10% 线性
        hot_s = {1: 100, 2: 75, 3: 55, 4: 45}.get((it.get("hot") or [0])[0], 35)
        lo = bisect_left(nets, it.get("net") or 0)
        amt_s = lo / n_nets * 100 if n_nets else 50
        if day_has_seal:
            ss = seal_score(it["ks"], it.get("kv"), it.get("kt")) if it.get("ks") else 0.0
            it["sc"] = round(0.30 * wr + 0.20 * cs_s + 0.15 * hot_s + 0.15 * amt_s + 0.20 * ss)
        else:
            it["sc"] = round(0.35 * wr + 0.25 * cs_s + 0.2 * hot_s + 0.2 * amt_s)
print("竞价数据:", _aq_hit, "/", sum(len(v) for v in board.values()),
      "| 开盘啦回填:", _kp_hit)

for d in board:
    board[d].sort(key=lambda x: -(x["net"] or 0))
board_js = json.dumps({"dates": DAYS, "byDate": board, "seats": SEAT_NAMES,
                       "quotes": QUOTES, "reasons": REASONS, "nmap": CODE_NAME},
                      ensure_ascii=False)
print("个股榜:", sum(len(v) for v in board.values()), "条 /", len(board), "个交易日",
      "| 席位索引:", len(SEAT_NAMES), "| 卖出席位组:", len(sell_by), "| 行情:", len(QUOTES))

def w(x, d=2, suffix=""):
    return ("-" if x is None else ("%.*f%s" % (d, x, suffix)))

# ---------- 生成HTML ----------
def fmt_amt(v):
    return "%.0f万" % (v / 1e4) if abs(v) < 1e8 else "%.2f亿" % (v / 1e8)

def chg_cell(v):
    if v is None: return '<td class="n">—</td>'
    c = "up" if v > 0 else ("down" if v < 0 else "flat")
    return '<td class="%s">%+.2f%%</td>' % (c, v)

total_buy = sum(s["buy"] for s in seats)
all_d1 = [r["d1"] for s in seats for r in s["recs"] if r["d1"] is not None]
overall_avg = sum(all_d1) / len(all_d1)
overall_win = sum(1 for v in all_d1 if v > 0) / len(all_d1) * 100

rows_js = json.dumps([{
    "seat": s["seat"], "alias": s["alias"], "days": s["days"],
    "buy": s["buy"], "net": s["net"], "n": s["n_stocks"],
    "win": s["win"], "lose": s["lose"], "wr": s["win_rate"], "avg": s["avg_d1"],
    "recs": s["recs"],
} for s in seats], ensure_ascii=False)

tpl_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "kpl_template.html")
html = io.open(tpl_path, encoding="utf-8").read()
BUILD = time.strftime("%Y-%m-%d %H:%M")
html = html.replace("__DATA__", rows_js).replace("__BOARD__", board_js).replace("__BUILD__", BUILD)

OUT_MAIN = "龙虎榜游资席位追踪.html"
OUT_TDX = "龙虎榜游资席位追踪_通达信嵌入版.html"
LEGACY = {"龙虎榜游资席位10日追踪.html": OUT_MAIN,
          "龙虎榜游资席位10日追踪_通达信嵌入版.html": OUT_TDX}

open(OUT_MAIN, "w", encoding="utf-8").write(html)
print("HTML 已生成:", OUT_MAIN)

# 通达信嵌入版：默认开启联动（点击个股名 → 通达信个股K线）
_tdx = html.replace("let TDX_MODE = detectTdx();", "let TDX_MODE = true;  /* 通达信嵌入版：默认开启联动 */")
assert "let TDX_MODE = true;" in _tdx, "TDX_MODE 替换失败"
open(OUT_TDX, "w", encoding="utf-8").write(_tdx)
print("通达信嵌入版已生成:", OUT_TDX)

# 兼容旧文件名（通达信定制版面里可能仍指向旧路径），硬链接副本不额外占空间
for old, src in LEGACY.items():
    try:
        if os.path.exists(old):
            os.remove(old)
        try:
            os.link(src, old)              # NTFS 硬链接：内容始终与新文件同步
        except Exception:
            import shutil
            shutil.copyfile(src, old)
        print("兼容副本:", old)
    except Exception as e:
        print("兼容副本跳过:", old, e)

# 控制台摘要
print("\nTOP20席位预览:")
for s in seats[:20]:
    avg = s["avg_d1"]
    print("%2d天 | 买%-9s 净%-9s | 胜率%-6s | 次日均%s | %s %s" % (
        s["days"], fmt_amt(s["buy"]), fmt_amt(s["net"]),
        ("%.0f%%" % (s["win_rate"] * 100)) if s["win_rate"] is not None else "-",
        ("%+.2f%%" % avg) if avg is not None else "-",
        s["seat"], s["alias"]))
