# -*- coding: utf-8 -*-
"""云端轻量报表：把 25MB 完整报表裁剪成最近 N 个交易日，避免境外线路限速导致页面空白。

背景：GitHub Pages 在国内约 37KB/s，25MB HTML（gzip 7MB）需 3 分钟以上，
浏览器在数据脚本下载完之前只渲染出框架，表格全空（表现为「没有数据」）。

做法（纯后处理，不改 kpl_lhb_report.py / 模板 / 本地报表）：
  1. 从生成的 HTML 中提取 DATA_ALL、BOARD 两个 JSON 块
  2. 只保留最近 N 个交易日的 byDate 明细与席位 recs，并按窗口重算席位汇总
  3. 数值压缩（金额取整、比例保留 2 位）+ separators 紧凑序列化
  4. 注入「数据加载中」遮罩，HTML 末尾移除

环境变量 LHB_SLIM_DAYS 可调整天数（默认 30）。
"""
from __future__ import annotations

import io
import json
import os
import re

DEC = json.JSONDecoder()
DEFAULT_DAYS = int(os.environ.get("LHB_SLIM_DAYS", "20"))

MASK = (
    '<div id="slimLoad" style="position:fixed;inset:0;z-index:99999;'
    'background:#0f1420;color:#e8ecf5;display:flex;align-items:center;'
    'justify-content:center;flex-direction:column;font:16px/1.9 '
    '-apple-system,\'Microsoft YaHei\',sans-serif;text-align:center">'
    '<div style="font-size:18px;margin-bottom:8px">正在加载报表数据…</div>'
    '<div style="font-size:13px;color:#9aa7c0">云端轻量版 · 最近 __DAYS__ 个交易日，'
    '首次加载约需十几秒</div></div>'
)
UNMASK = (
    '<script>var _m=document.getElementById("slimLoad");if(_m)_m.remove();</script>'
)

# 云端「一键更新」按钮：仅注入到轻量版（本地完整报表不受影响）。
# 令牌通过环境变量 LHB_UPDATE_TOKEN 在生成报表时写入，取自 GitHub Secrets。
# 必须用「仅授权本仓库 Actions 读写」的 fine-grained token，切勿用高权限 classic token。
UPDATE_TOKEN = os.environ.get("LHB_UPDATE_TOKEN", "").strip()
UPDATE_SCRIPT = (
    '<span class="fresh" id="cloudUpd" style="cursor:pointer;user-select:none" '
    'title="触发云端重新抓数据，完成后自动刷新">🔄 一键更新</span>'
    '<script>'
    '(function(){'
    'var anchor=document.getElementById("cloudUpd");'
    'var tip=document.getElementById("freshTip");'
    'if(anchor&&tip&&tip.parentNode)tip.parentNode.insertBefore(anchor,tip.nextSibling);'
    'var TOKEN="__UPDATE_TOKEN__";'
    'var API="https://api.github.com/repos/chyucoolas/lhb-report/actions/workflows/daily.yml/dispatches";'
    'var WFPAGE="https://github.com/chyucoolas/lhb-report/actions/workflows/daily.yml";'
    'var busy=false,POLL_MAX=45;'
    'function stamp(){return Date.now();}'
    'function getVer(cb){'
    'fetch("version.json?t="+stamp(),{cache:"no-store"}).then(function(r){return r.json();})'
    '.then(function(v){cb(v&&v.build||"");}).catch(function(){cb("");});}'
    'function setTxt(s){if(anchor)anchor.textContent=s;}'
    'function poll(old,n){'
    'if(n>=POLL_MAX){setTxt("🔄 一键更新");busy=false;return;}'
    'getVer(function(b){'
    'if(b&&b!==old){setTxt("✅ 已更新，正在刷新…");location.reload();return;}'
    'setTxt("⏳ 云端更新中 "+n*10+"s");'
    'setTimeout(function(){poll(old,n+1);},10000);'
    '});}'
    'function run(){'
    'if(busy)return;'
    'if(!TOKEN||TOKEN.indexOf("github_pat_")!==0){'
    'window.open(WFPAGE,"_blank");return;}'
    'if(!confirm("触发云端重新抓数据？\\n约 2 分钟完成，页面会自动刷新。"))return;'
    'busy=true;setTxt("⏳ 提交中…");'
    'getVer(function(old){'
    'fetch(API,{method:"POST",headers:{"Authorization":"Bearer "+TOKEN,'
    '"Accept":"application/vnd.github+json","Content-Type":"application/json",'
    '"X-GitHub-Api-Version":"2022-11-28"},body:JSON.stringify({ref:"main"})})'
    '.then(function(r){if(r.status!==204)throw new Error("HTTP "+r.status);'
    'setTxt("⏳ 已提交，等待生成…");setTimeout(function(){poll(old,1);},5000);})'
    '.catch(function(e){setTxt("🔄 一键更新");busy=false;'
    'alert("触发失败："+e.message+"\\n请到 GitHub Actions 页面手动运行。");'
    'window.open(WFPAGE,"_blank");});'
    '});}'
    'if(anchor)anchor.addEventListener("click",run);'
    '})();'
    '</script>'
).replace("__UPDATE_TOKEN__", UPDATE_TOKEN)


def _find_blocks(h):
    out = {}
    for key in ("const DATA_ALL", "const BOARD"):
        i = h.find(key)
        if i < 0:
            raise ValueError("找不到数据块 " + key)
        s = h.find("=", i) + 1
        while s < len(h) and h[s] in " \t\r\n":
            s += 1
        obj, end = DEC.raw_decode(h[s:])
        out[key] = (s, s + end, obj)
    return out


def _clean(o):
    """递归压缩数值：金额（元）取整，比例/价格保留 2 位。"""
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_clean(v) for v in o]
    if isinstance(o, float):
        if o != o or o in (float("inf"), float("-inf")):
            return None
        return int(o) if abs(o) >= 1000 else round(o, 2)
    return o


def _reseat(x):
    """按裁剪后的 recs 重算席位汇总，保证轻量版内部自洽。"""
    recs = x.get("recs") or []
    dates = {r.get("date") for r in recs if r.get("date")}
    codes = {r.get("code") for r in recs if r.get("code")}
    d1s = [r["d1"] for r in recs if r.get("d1") is not None]
    win = sum(1 for v in d1s if v > 0)
    x["days"] = len(dates)
    x["buy"] = sum((r.get("buy") or 0) for r in recs)
    x["net"] = sum((r.get("net") or 0) for r in recs)
    x["n"] = len(codes)
    x["win"] = win
    x["lose"] = len(d1s) - win
    x["wr"] = (win / len(d1s)) if d1s else None
    x["avg"] = (sum(d1s) / len(d1s)) if d1s else None
    return x


def slim_html(src, dst, keep=None):
    """生成轻量版，返回 (新文件字符数, 保留的交易日数)。失败抛异常由调用方回退。"""
    keep = int(keep or DEFAULT_DAYS)
    h = io.open(src, encoding="utf-8", errors="ignore").read()
    blocks = _find_blocks(h)
    s1, e1, data = blocks["const DATA_ALL"]
    s2, e2, board = blocks["const BOARD"]
    if not (e1 <= s2):
        raise ValueError("数据块顺序异常")

    days = board.get("dates") or []
    cut_days = days[-keep:] if len(days) > keep else list(days)
    cut = set(cut_days)
    board["dates"] = cut_days
    board["byDate"] = {
        k: v for k, v in (board.get("byDate") or {}).items() if k in cut
    }
    kept = []
    for x in data:
        x["recs"] = [r for r in (x.get("recs") or []) if r.get("date") in cut]
        if not x["recs"]:
            continue          # 窗口内无记录的席位：默认视图本就不显示，删掉无损
        _reseat(x)
        kept.append(x)
    data = kept

    js1 = json.dumps(_clean(data), ensure_ascii=False, separators=(",", ":"))
    js2 = json.dumps(_clean(board), ensure_ascii=False, separators=(",", ":"))
    # 从后往前替换，避免偏移
    h = h[:s2] + js2 + h[e2:]
    h = h[:s1] + js1 + h[e1:]

    h, n = re.subn(r"(<body[^>]*>)",
                   lambda m: m.group(1) + MASK.replace("__DAYS__", str(len(cut_days))),
                   h, count=1)
    if not n:
        raise ValueError("找不到 <body> 标签")
    h = h.replace("</body>", UNMASK + UPDATE_SCRIPT + "</body>", 1)

    io.open(dst, "w", encoding="utf-8").write(h)
    return len(h), len(cut_days)


if __name__ == "__main__":
    import sys

    a = sys.argv[1:]
    src = a[0] if a else "龙虎榜游资席位追踪.html"
    dst = a[1] if len(a) > 1 else "public/report.html"
    n, d = slim_html(src, dst)
    print("[SLIM] %s -> %s | %d 字符 | 保留 %d 个交易日"
          % (src, dst, n, d))
