# -*- coding: utf-8 -*-
"""把最新报表同步到资料库并重新发布公开链接（供 update.py 每日自动调用）

做了什么：
    1. 覆盖导入 龙虎榜游资席位追踪.html 到资料库 page 节点 Kpi0uhWpQiKXOIH7UQdV9z
    2. 重新发布，公开链接保持不变：https://workbuddy.link/p/Kpi0uhWpQiKXOIH7UQdV9z

无论成功失败都退出码 0（本地报表已生成，同步失败不应中断日更流程），
状态用 [SYNC-OK] / [SYNC-FAIL] 前缀打印，方便上层汇报。
"""
import os
import subprocess
import sys

NODE_ID = "Kpi0uhWpQiKXOIH7UQdV9z"
PUB_URL = "https://workbuddy.link/p/" + NODE_ID
HTML = os.path.join(os.path.dirname(os.path.abspath(__file__)), "龙虎榜游资席位追踪.html")
SKILL = os.environ.get(
    "LIB_SKILL_DIR",
    r"D:\WorkBuddy\resources\app.asar.unpacked\resources\plugins\workbuddy-builtin\skills\library",
)
IMPORT = os.path.join(SKILL, "page", "import_html.py")
PUBLISH = os.path.join(SKILL, "page", "publish_page.py")

ENV = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")


def run(script, args, tag):
    try:
        r = subprocess.run([sys.executable, script] + args,
                           capture_output=True, text=True, encoding="utf-8",
                           errors="ignore", env=ENV, timeout=600)
        out = (r.stdout or "") + (r.stderr or "")
        ok = ("KS_IMPORT_OK" in out) if tag == "import" else ("KS_PAGE_PUBLISH" in out)
        return ok, out.strip()[-400:]
    except Exception as e:                                   # noqa: BLE001
        return False, repr(e)


def main():
    if not os.path.exists(HTML):
        print("[SYNC-FAIL] 找不到 %s" % HTML)
        return
    ok1, msg1 = run(IMPORT, [HTML, "--node-block-id", NODE_ID], "import")
    if not ok1:
        print("[SYNC-FAIL] 覆盖导入失败：%s" % msg1)
        return
    print("[SYNC] 覆盖导入成功 -> 资料库节点 %s" % NODE_ID)

    ok2, msg2 = run(PUBLISH, ["--node-id", NODE_ID], "publish")
    if not ok2:
        print("[SYNC-FAIL] 重新发布失败：%s" % msg2)
        return
    print("[SYNC-OK] 已重新发布，公开链接（不变）：%s" % PUB_URL)


if __name__ == "__main__":
    main()
