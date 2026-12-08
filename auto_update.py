# -*- coding: utf-8 -*-
"""本机自动更新调度器（供 Windows 计划任务调用）

两个入口：
    python auto_update.py --daily      # 每天 20:30 触发：数据+报表+发布
    python auto_update.py --catchup    # 登录时触发：补跑错过的更新，并补发布

设计要点：
    1. 错过的日子靠 Windows 计划任务的 StartWhenAvailable 在开机后补跑；
    2. 开机时若 WorkBuddy 还没起来，发布（sync_library）会失败 —— 不报错，
       等登录脚本再试，最多重试 5 次（每次间隔 60 秒）；
    3. 用 stamp 文件记录「最后一次发布成功」，避免每次登录都重复发布；
    4. 节假日没数据时不重复空跑（用 last_attempt.txt 记当天已尝试）。
"""
import json
import os
import re
import subprocess
import sys
import time
from datetime import date, datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
ENV = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
PY = sys.executable

RAW = "kpl_lhb_raw.json"
REPORT = "龙虎榜游资席位追踪.html"
STAMP = "_sync_stamp.txt"          # 上次成功发布的时间
ATTEMPT = "_last_attempt.txt"      # 上次尝试运行的日期
LOCK = "_auto_update.lock"         # 进程锁，防止 daily 与 catchup 并发撞车


def report_build_day():
    """从报表 HTML 的 const BUILD = 'YYYY-MM-DD HH:MM' 读出报表构建日期。"""
    try:
        size = os.path.getsize(REPORT)
        with open(REPORT, encoding="utf-8", errors="ignore") as f:
            f.seek(max(0, size - 300000))  # BUILD 常量在数据之后、文件尾部附近
            tail = f.read()
        m = re.search(r"const\s+BUILD\s*=\s*'(\d{4}-\d{2}-\d{2})", tail)
        return m.group(1) if m else ""
    except Exception:
        return ""


def acquire_lock():
    """拿进程锁：已有存活实例在跑则返回 False。用 PID 校验，避免陈旧锁卡死。"""
    for _ in range(2):
        if os.path.exists(LOCK):
            try:
                pid = int(read_text(LOCK))
                alive = pid > 0 and _pid_alive(pid)
            except Exception:
                alive = False
            if alive:
                return False
        try:
            with open(LOCK, "w", encoding="utf-8") as f:
                f.write(str(os.getpid()))
            return True
        except Exception:
            return True
    return False


def _pid_alive(pid):
    try:
        out = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid],
                             capture_output=True, text=True, timeout=10)
        return str(pid) in out.stdout
    except Exception:
        return False


def release_lock():
    try:
        os.remove(LOCK)
    except OSError:
        pass


def log(msg):
    line = "%s  %s" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line, flush=True)
    with open("auto_update.log", "a", encoding="utf-8") as f:
        f.write(line + "\n")


def read_text(p, default=""):
    try:
        with open(p, encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return default


def last_data_day():
    try:
        raw = json.load(open(RAW, encoding="utf-8"))
        return raw["days"][-1]
    except Exception:
        return ""


def expected_day(now=None):
    """按工作日推算「应该已经有的最新交易日」。不考虑法定节假日，
    节假日没数据时 update_today 会自然跳过，靠 ATTEMPT 标记避免重复空跑。"""
    now = now or datetime.now()
    d = now.date()
    # 19:00 之前，当天龙虎榜还没出齐，仍视作上一交易日
    if d.weekday() < 5 and now.hour >= 19:
        target = d
    else:
        target = d - timedelta(days=1)
        while target.weekday() >= 5:
            target -= timedelta(days=1)
    return target.strftime("%Y-%m-%d")


def run(script, args, timeout, label, expect=None):
    """执行子脚本，完整输出落到 detail_<date>.log（计划任务看不到控制台，必须自己留痕）。

    expect 不为空时，除了退出码还要求输出里出现该标记才算成功
    —— sync_library.py 无论成败都 exit 0，必须看 [SYNC-OK]。
    """
    t0 = time.time()
    log("开始 %s（%s %s）" % (label, script, " ".join(args)))
    tmp = "_step_out.txt"
    ok = False
    try:
        with open(tmp, "w", encoding="utf-8", errors="ignore") as fh:
            r = subprocess.run([PY, "-u", script] + args, env=ENV, timeout=timeout,
                               stdout=fh, stderr=subprocess.STDOUT)
        out = read_text(tmp)
        ok = (r.returncode == 0) and (expect is None or expect in out)
    except subprocess.TimeoutExpired:
        out = "（超时）"
        log("超时：%s 超过 %d 秒" % (label, timeout))
    except Exception as e:                                   # noqa: BLE001
        out = repr(e)
    with open("detail_%s.log" % datetime.now().strftime("%Y%m%d"), "a",
              encoding="utf-8", errors="ignore") as fh:
        fh.write("\n\n===== %s  %s %s =====\n%s"
                 % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), script, " ".join(args), out))
    try:
        os.remove(tmp)
    except OSError:
        pass
    log("结束 %s，用时 %.0f 秒，%s" % (label, time.time() - t0, "成功" if ok else "失败"))
    return ok


def missed_workdays(last, end):
    """列出 last（不含）到 end（含）之间缺的工作日日期。"""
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


def do_update():
    # 先补数据窗口里的空窗：关机几天后开机，中间的交易日默认增量（今天+昨天）抓不到。
    # 只补「预期日之前」的缺口，周末/节假日由 update_today 自然跳过（无数据不进窗口）。
    last, exp = last_data_day(), expected_day()
    gaps = missed_workdays(last, exp)
    if len(gaps) >= 2:                     # 缺 2 天以上才算空窗（1 天交给正常增量覆盖）
        log("发现数据空窗 %s ~ %s（%d 个工作日），先补缺口" % (gaps[0], gaps[-1], len(gaps)))
        run("update_today.py", ["--start", gaps[0], "--end", gaps[-1]], 2400, "补数据空窗")
    ok = run("update.py", ["--skip-sync"], 3600, "数据+报表")
    if ok:
        mark_attempt()
    return ok


def do_sync(retries=5, gap=60):
    """发布到资料库。WorkBuddy 未启动时会失败，重试等到它起来。"""
    for i in range(1, retries + 1):
        ok = run("sync_library.py", [], 600, "发布到资料库（第%d次）" % i, expect="[SYNC-OK]")
        if ok:
            with open(STAMP, "w", encoding="utf-8") as f:
                f.write(datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            return True
        if i < retries:
            time.sleep(gap)
    log("发布未成功：确认 WorkBuddy 是否在运行、是否已登录")
    return False


def mark_attempt():
    with open(ATTEMPT, "w", encoding="utf-8") as f:
        f.write(datetime.now().strftime("%Y-%m-%d"))


def need_update():
    """数据是否落后于预期交易日。"""
    last, exp = last_data_day(), expected_day()
    if not last:
        return True, "无本地数据"
    if last < exp:
        attempted = read_text(ATTEMPT) == datetime.now().strftime("%Y-%m-%d")
        if attempted:
            return False, "数据 %s，预期 %s，今天已尝试过（可能节假日/未发布），跳过" % (last, exp)
        return True, "数据 %s < 预期 %s" % (last, exp)
    return False, "数据已是最新 %s" % last


def need_sync():
    """本地报表是否比上次发布更新，且报表数据已跟上数据缓存。

    关键：早前出现过「数据缓存已更新到今日，但 HTML 生成步骤被撞车中断，
    报表仍是旧日期」的情况，此时若只看文件 mtime 会把陈旧报表发布出去。
    因此发布前强制校验：报表的 BUILD 数据日期不能落后于数据缓存最新日期。
    """
    if not os.path.exists(REPORT):
        return False, "无报表文件"
    bday, dday = report_build_day(), last_data_day()
    if bday and dday and bday < dday:
        log("报表数据落后：报表 %s < 缓存 %s，先重建报表再发布" % (bday, dday))
        ok = run("kpl_lhb_report.py", [], 1800, "重建报表（补齐数据）")
        if not ok:
            return False, "报表重建失败，不发布陈旧数据"
        bday = report_build_day()
        log("报表重建后数据日期：%s" % bday)
    stamp = read_text(STAMP)
    if not stamp:
        return True, "从未发布成功"
    try:
        t = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S").timestamp()
    except ValueError:
        return True, "stamp 损坏"
    if os.path.getmtime(REPORT) > t + 30:
        return True, "报表比上次发布新（数据 %s）" % bday
    return False, "已发布过（%s）" % stamp


def synced_after_today_1900():
    """今天 19:00 之后是否成功发布过（当天龙虎榜通常 18:00 前后出齐）。"""
    stamp = read_text(STAMP)
    if not stamp:
        return False
    try:
        t = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return False
    now = datetime.now()
    if t.date() != now.date():
        return False
    return t.hour >= 19


def main():
    mode = "daily"
    if "--catchup" in sys.argv:
        mode = "catchup"

    log("=== 触发模式：%s ===" % mode)

    if not acquire_lock():
        log("已有更新实例在运行，本次跳过（防止并发撞车）")
        return 0
    try:
        return _main_locked(mode)
    finally:
        release_lock()


def _main_locked(mode):
    if mode == "daily":
        # 幂等保护：今天 19:00 之后已经成功发布过、且数据是最新的，就不再重复跑 8 分钟。
        # （19:00 之前跑的可能是当天未出齐的数据，不能当作已完成）
        need, why = need_update()
        if not need and synced_after_today_1900():
            log("今日已发布过（%s），跳过" % why)
            return 0
        ok = do_update()
        if ok:
            do_sync()
        else:
            log("更新失败，不发布（保留线上旧版本）")
        return 0

    # catchup：先把数据补齐，再补发布
    need, why = need_update()
    log("数据检查：%s" % why)
    if need:
        do_update()

    need, why = need_sync()
    log("发布检查：%s" % why)
    if need:
        do_sync(retries=5, gap=60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
