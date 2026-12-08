# -*- coding: utf-8 -*-
"""
等待东财 kline 限流解除后，自动补齐历史 1 分钟分时并重建报表。
设计要点：
  - 每 90s 探一次东财 kline 可用性（单请求、8s 超时，不会延长封禁）。
  - 解封后运行 `kpl_tick.py --only-hist`（增量落盘，断点可续）。
  - 补齐后运行 `kpl_lhb_report.py` 重建 HTML。
  - 单进程预算 ~540s；被外部 600s 上限杀掉也无妨，增量缓存已落盘，重跑即续。
  - 状态写入 .backfill_status，便于外部查看。
"""
import time
import json
import os
import sys
import subprocess

BASE = os.path.dirname(os.path.abspath(__file__))
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
STATUS = os.path.join(BASE, ".backfill_status")
CACHE = os.path.join(BASE, "kpl_tick_cache.json")
RAW = os.path.join(BASE, "kpl_lhb_raw.json")


def status(s):
    try:
        open(STATUS, "w", encoding="utf-8").write("%s  %s" % (time.strftime("%H:%M:%S"), s))
    except Exception:
        pass


def em_alive():
    """单请求探测东财 kline（push2his）是否恢复历史 1 分钟"""
    u = ("https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=1.600353"
         "&klt=1&fqt=1&beg=20260630&end=20260630&fields1=f1&fields2=f51,f52")
    try:
        r = subprocess.run(["curl", "-s", "--compressed", "--max-time", "8", "-A", UA, u],
                           capture_output=True, timeout=12)
        d = json.loads(r.stdout.decode("utf-8", "ignore") or "{}")
        return len((d.get("data") or {}).get("klines") or []) > 0
    except Exception:
        return False


def target_count():
    try:
        raw = json.load(open(RAW, encoding="utf-8"))
        return len({(r["date"], r["code"]) for r in raw["buys"]})
    except Exception:
        return -1


def cached_count():
    try:
        return len(json.load(open(CACHE, encoding="utf-8")))
    except Exception:
        return 0


def main():
    budget = time.time() + 540
    tc = target_count()
    status("WAITING em_alive=%s target=%d cached=%d" % (em_alive(), tc, cached_count()))
    while time.time() < budget:
        if em_alive():
            status("RECOVERED -> 启动历史补抓 (cached=%d/%d)" % (cached_count(), tc))
            print("RECOVERED at", time.strftime("%H:%M:%S"))
            # 解封窗口可能很短，剩余不足 2 分钟则本轮只探活，下一轮再抓
            if budget - time.time() > 120:
                try:
                    subprocess.run([sys.executable, "kpl_tick.py", "--only-hist"],
                                  cwd=BASE, timeout=int(budget - time.time() - 10))
                except Exception as e:
                    print("kpl_tick 中断(可能超预算):", e)
                cc = cached_count()
                if tc > 0 and cc >= tc:
                    status("REPORTING cached=%d/%d" % (cc, tc))
                    print("历史补齐完成，重建报表...")
                    try:
                        subprocess.run([sys.executable, "kpl_lhb_report.py"], cwd=BASE, timeout=300)
                    except Exception as e:
                        print("report 失败:", e)
                    status("DONE cached=%d/%d" % (cc, tc))
                    print("DONE")
                    return
                else:
                    status("PARTIAL cached=%d/%d (relaunch)" % (cc, tc))
                    print("PARTIAL", cc, tc)
                    return
            else:
                status("RECOVERED但预算不足，继续等待 (cached=%d/%d)" % (cached_count(), tc))
        time.sleep(90)

    status("TIMEOUT_WAITING (relaunch) cached=%d/%d" % (cached_count(), tc))
    print("TIMEOUT_WAITING")


if __name__ == "__main__":
    main()
