# -*- coding: utf-8 -*-
"""一键更新龙虎榜报表：抓数据 → 算连板 → 补卖出席位/行情 → 补分时 → 生成 HTML

用法：
    python update.py                 # 默认：在现有窗口上增量更新今天+昨天（含分时增量补齐）
    python update.py --days 60        # 重建为最近 60 个交易日（会覆盖窗口！）
    python update.py --days 120       # 最近 120 个交易日（约半年，会覆盖窗口！）
    python update.py --start 2026-06-01
    python update.py --skip-tick      # 跳过 1 分钟分时补齐

注意：不带 --days/--start 时走增量模式（update_today.py），不会缩短现有数据窗口；
      显式指定 --days/--start 时用 kpl_lhb_collect.py 重新构建窗口（会覆盖 kpl_lhb_raw.json）。
"""
import argparse
import json
import os
import subprocess
import sys
import time
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
ENV = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")

STEPS = [
    ("① 抓取龙虎榜明细", "kpl_lhb_collect.py", True),   # True: 需要透传 --days/--start/--end
    ("② 计算几天几板", "kpl_lianban.py", False),
    ("③ 补卖出席位与行情", "kpl_detail.py", False),
    ("④ 补 1 分钟分时", "kpl_tick.py", False),
    ("⑤ 生成 HTML 报表", "kpl_lhb_report.py", False),
]


def run(script, extra, title, timeout=None, optional=False):
    """执行一个步骤。timeout 超时或 optional 步骤失败时不再中断整体流程。"""
    t0 = time.time()
    print("\n===== %s  (%s) =====" % (title, script), flush=True)
    try:
        r = subprocess.run([sys.executable, script] + extra, env=ENV, timeout=timeout)
    except subprocess.TimeoutExpired:
        print("\n[超时] %s 超过 %d 秒，跳过（不影响后续报表生成）" % (script, timeout), flush=True)
        return False
    dt = time.time() - t0
    if r.returncode != 0:
        if optional:
            print("\n[警告] %s 退出码 %d，跳过该步继续（可选步骤）" % (script, r.returncode))
            return False
        print("\n[失败] %s 退出码 %d，已中止。请把上面的错误信息发我。" % (script, r.returncode))
        sys.exit(r.returncode)
    print("----- 完成，用时 %.0f 秒 -----" % dt, flush=True)
    return True


def publish_to_dir(dst):
    """把报表发布到本地目录（云服务器上由 nginx 直接对外提供）。
    先写临时文件再原子替换，避免访问者下载到写了一半的 20MB 文件。"""
    import shutil
    src = "龙虎榜游资席位追踪.html"
    if not os.path.exists(src):
        print("\n[发布] 找不到 %s，跳过" % src)
        return False
    # 防御：若 data 分支恢复步骤误把 public 写成同名文件，先删掉再建目录
    if os.path.exists(dst) and not os.path.isdir(dst):
        os.remove(dst)
    os.makedirs(dst, exist_ok=True)
    try:
        raw = json.load(open("kpl_lhb_raw.json", encoding="utf-8"))
        days = raw["days"]
        info = {"build": time.strftime("%Y-%m-%d %H:%M:%S"),
                "first": days[0], "last": days[-1], "days": len(days),
                "stocks": sum(1 for r in raw["buys"] if r["date"] == days[-1])}
    except Exception:
        info = {"build": time.strftime("%Y-%m-%d %H:%M:%S")}
    slim_days = None
    try:
        tmp = os.path.join(dst, ".index.html.tmp")
        # 云端轻量版：裁剪到最近若干交易日，避免境外线路限速导致
        # 25MB 大文件下载不完、表格一直空白。失败则回退完整报表。
        try:
            from slim_report import slim_html
            _n, slim_days = slim_html(src, tmp)
            print("\n[发布] 轻量版 %d 字符 / 最近 %d 个交易日" % (_n, slim_days))
        except Exception as se:                              # noqa: BLE001
            print("\n[发布] 轻量版生成失败，回退完整报表：%r" % (se,))
            shutil.copyfile(src, tmp)
        os.replace(tmp, os.path.join(dst, "index.html"))
        shutil.copyfile(os.path.join(dst, "index.html"),
                        os.path.join(dst, ".report.html.tmp"))
        os.replace(os.path.join(dst, ".report.html.tmp"),
                   os.path.join(dst, "report.html"))
        if slim_days:
            info["slim_days"] = slim_days
        with open(os.path.join(dst, "version.json"), "w", encoding="utf-8") as f:
            json.dump(info, f, ensure_ascii=False)
        print("\n[发布] 已写入 %s（report.html %.2f MB，数据至 %s）"
              % (dst, os.path.getsize(os.path.join(dst, "report.html")) / 1048576,
                 info.get("last", "?")))
        return True
    except Exception as e:                                  # noqa: BLE001
        print("\n[发布] 写入 %s 失败：%r" % (dst, e))
        return False


def _last_data_day():
    try:
        return json.load(open("kpl_lhb_raw.json", encoding="utf-8"))["days"][-1]
    except Exception:
        return ""


def _expected_day(now=None):
    """预期最新交易日（工作日推算，不含法定节假日；节假日无数据自然跳过）。"""
    from datetime import datetime as _dt
    now = now or _dt.now()
    d = now.date()
    if d.weekday() < 5 and now.hour >= 19:
        target = d
    else:
        target = d - timedelta(days=1)
        while target.weekday() >= 5:
            target -= timedelta(days=1)
    return target.strftime("%Y-%m-%d")


def _missed_workdays(last, end):
    out = []
    if not last or not end or last >= end:
        return out
    try:
        d = date.fromisoformat(last) + timedelta(days=1)
        e = date.fromisoformat(end)
    except ValueError:
        return out
    while d <= e:
        if d.weekday() < 5:
            out.append(d.strftime("%Y-%m-%d"))
        d += timedelta(days=1)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=None, help="最近多少个交易日（默认 40）")
    ap.add_argument("--start", default=None, help="起始日 YYYY-MM-DD（覆盖 --days）")
    ap.add_argument("--end", default=None, help="截止日 YYYY-MM-DD（默认今天）")
    ap.add_argument("--skip-tick", action="store_true", help="跳过分时补齐（更快）")
    ap.add_argument("--with-tick", action="store_true", help="(已默认包含) 兼容保留")
    ap.add_argument("--skip-sync", action="store_true", help="跳过资料库上传+发布同步")
    ap.add_argument("--tick-backfill", action="store_true",
                    help="报表发布后再跑历史分时回填（很慢，默认关闭）")
    ap.add_argument("--publish-dir", default=None,
                    help="把生成的 HTML 复制到该目录（index.html），用于云服务器 nginx 托管")
    ap.add_argument("--cloud", action="store_true",
                    help="云端模式：跳过行情快照与分时两个慢/易限流步骤（报表实时行情由浏览器直连腾讯，不受影响）")
    a = ap.parse_args()

    extra = []
    if a.start:
        extra += ["--start", a.start]
    elif a.days:
        extra += ["--days", str(a.days)]
    if a.end:
        extra += ["--end", a.end]

    t_all = time.time()
    default_mode = not (a.start or a.days)
    if default_mode:
        # 增量模式：不重建窗口，update_today 已含连板/卖出/行业。
        # 先补数据窗口到预期交易日之间的空窗（断更/云端首次运行都有用），
        # 否则只抓「今天+昨天」会让中间交易日一直缺失。
        last, exp = _last_data_day(), _expected_day()
        gaps = _missed_workdays(last, exp)
        if len(gaps) >= 2:
            print("\n[空窗补齐] 数据 %s → 预期 %s，中间缺 %d 个工作日，先补"
                  % (last, exp, len(gaps)), flush=True)
            run("update_today.py", ["--start", gaps[0], "--end", gaps[-1]],
                "⓪ 补数据空窗", timeout=2400)
        # 分时只补最近 6 个交易日（--recent-only，分钟级），历史回填放在报表之后单独跑，
        # 避免历史缺口把日更流程卡住导致报表/发布迟迟不更新。
        steps = [
            ("① 增量更新龙虎榜+连板+卖出席位", "update_today.py", False, [], False, 2400),
            ("② 补行情快照", "kpl_detail.py", False, [], True, 900),
            # 开盘啦：涨停原因/题材/封单/封板时间（可选，失败不影响报表）
            ("②b 抓开盘啦涨停原因", "kaipanla_api.py", False, ["--quiet"], True, 120),
            # 分时是可选步骤：限时 12 分钟，超时/失败都不阻塞报表与发布
            ("③ 补最近6日分时（快速）", "kpl_tick.py", False, ["--recent-only", "6"], True, 720),
            ("④ 生成 HTML 报表", "kpl_lhb_report.py", False, [], False, 1800),
        ]
        if a.cloud:
            # 云端模式：行情快照与分时依赖国内接口，云端调用慢且易限流（实测会拖 20 分钟），
            # 二者都只是增强项——报表里的实时行情由浏览器直连腾讯，分时缺失不影响主体。
            # 跳过它们，让云端稳定在几分钟内出报表、发布。
            skip = {"kpl_detail.py", "kpl_tick.py"}
            steps = [s for s in steps if s[1] not in skip]
            print("[云端] 已跳过行情快照与分时增强步骤，专注主体报表", flush=True)
    else:
        steps = [(t, s, w, [], False, None) for t, s, w in STEPS]
        if not a.with_tick:
            steps = [s for s in steps if s[1] != "kpl_tick.py"]
    for title, script, want_args, own_args, optional, timeout in steps:
        if a.skip_tick and script == "kpl_tick.py":
            print("\n===== %s  已跳过（--skip-tick）=====" % title)
            continue
        run(script, (extra if want_args else []) + own_args, title,
            timeout=timeout, optional=optional)

    if not a.skip_sync:
        print("\n===== ⑥ 同步到资料库并重新发布公开链接  (sync_library.py) =====", flush=True)
        run("sync_library.py", [], "⑥ 同步资料库+发布")

    if a.publish_dir:
        publish_to_dir(a.publish_dir)

    # 历史分时回填放在「报表已发布」之后，绝不阻塞线上更新
    if a.tick_backfill:
        print("\n===== ⑦ 历史分时回填（慢，不影响已发布的报表）=====", flush=True)
        run("kpl_tick.py", ["--only-hist"], "⑦ 历史分时回填")

    try:
        raw = json.load(open("kpl_lhb_raw.json", encoding="utf-8"))
        days = raw["days"]
        print("\n数据窗口：%s ~ %s（%d 个交易日）"
              % (days[0], days[-1], len(days)))
        print("累计用时 %.1f 分钟" % ((time.time() - t_all) / 60))
    except Exception:
        pass

    print("\n已生成：")
    for f in ("龙虎榜游资席位追踪.html", "龙虎榜游资席位追踪_通达信嵌入版.html"):
        if os.path.exists(f):
            print("  %s  (%.1f MB)" % (f, os.path.getsize(f) / 1048576))
    print("\n打开报表后按 Ctrl+F5 强制刷新；通达信定制版面需关掉「网页」控件重开。")


if __name__ == "__main__":
    main()
