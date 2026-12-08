# -*- coding: utf-8 -*-
"""快速通道：东财按日 1 分钟线，只补最近 6 个交易日的分时缺口。
独立写 kpl_tick_cache_recent.json（不与 kpl_tick.py 主进程冲突），跑完后合并进主缓存。
用法：python kpl_fill_recent.py
"""
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor

import kpl_tick as K

BASE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(BASE, "kpl_tick_cache_recent.json")


def main():
    raw = json.load(open(os.path.join(BASE, "kpl_lhb_raw.json"), encoding="utf-8"))
    dayset = set(raw["days"])
    recent = sorted(dayset)[-6:]
    close_map = {k: float(v["close"]) for k, v in raw["stocks"].items() if v.get("close")}
    try:
        main_cache = json.load(open(K.CACHE, encoding="utf-8"))
    except Exception:
        main_cache = {}
    need = {(r["date"], r["code"]) for r in raw["buys"]}
    todo = sorted({(d, c) for d, c in need if d in recent and (d + "|" + c) not in main_cache},
                  reverse=True)
    print("最近 %d 日缺口: %d 个(股×日)" % (len(recent), len(todo)), flush=True)

    try:
        out = json.load(open(OUT, encoding="utf-8"))
    except Exception:
        out = {}

    lock = __import__("threading").Lock()
    cnt = [0]

    def w(item):
        d, c = item
        if (d + "|" + c) in out:
            return
        rows = K.fetch_em_minute(c, d)
        if len(rows) < 30:
            time.sleep(1.5)
            rows = K.fetch_em_minute(c, d)
        if len(rows) < 30:
            return
        arr = sorted(rows, key=lambda x: x[0])
        exp = close_map.get(d + "|" + c)
        if exp and abs(arr[-1][1] / exp - 1) > K.TOL:
            return
        with lock:
            out[d + "|" + c] = arr
            cnt[0] += 1
            if cnt[0] % 30 == 0:
                json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
                print("  %d/%d 命中%d" % (cnt[0], len(todo), len(out)), flush=True)
        time.sleep(0.25)

    with ThreadPoolExecutor(max_workers=2) as ex:
        list(ex.map(w, todo))
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
    print("完成：命中 %d/%d → %s" % (cnt[0], len(todo), OUT), flush=True)


if __name__ == "__main__":
    main()
