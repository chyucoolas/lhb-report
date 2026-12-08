# -*- coding: utf-8 -*-
"""把「外壳页」发布到资料库节点 Kpi0uhWpQiKXOIH7UQdV9z（链接不变）。

用法：
    python cloud/sync_wrapper.py https://report.example.com
    python cloud/sync_wrapper.py 用户名.github.io/仓库名          # GitHub Pages（带路径）

作用：
    1. 读 cloud/wrapper_iframe.html，把 __CLOUD_HOST__ 替换成你的地址（可含路径）
    2. 覆盖导入资料库 page 节点并重新发布
    3. 之后这个链接就固定指向云端报表，无需再发布

注意：会覆盖节点现有内容（本地那份完整报表请勿删，万一要回滚可直接重新发布）。
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
NODE_ID = "Kpi0uhWpQiKXOIH7UQdV9z"
PUB_URL = "https://workbuddy.link/p/" + NODE_ID
SKILL = os.environ.get(
    "LIB_SKILL_DIR",
    r"D:\WorkBuddy\resources\app.asar.unpacked\resources\plugins\workbuddy-builtin\skills\library",
)
IMPORT = os.path.join(SKILL, "page", "import_html.py")
PUBLISH = os.path.join(SKILL, "page", "publish_page.py")
ENV = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")


def run(script, args, tag):
    r = subprocess.run([sys.executable, script] + args, capture_output=True, text=True,
                       encoding="utf-8", errors="ignore", env=ENV, timeout=600)
    out = (r.stdout or "") + (r.stderr or "")
    ok = ("KS_IMPORT_OK" in out) if tag == "import" else ("KS_PAGE_PUBLISH" in out)
    return ok, out.strip()[-400:]


def main():
    if len(sys.argv) < 2:
        print("用法: python cloud/sync_wrapper.py https://你的域名  或  用户名.github.io/仓库名")
        return 2
    host = sys.argv[1].strip().rstrip("/")
    host = re.sub(r"^https?://", "", host)
    # 支持 GitHub Pages 那种「域名/仓库名」的带路径地址；只拒绝明显非法输入
    if not host or " " in host:
        print("地址无效：", host)
        return 2

    src = os.path.join(HERE, "wrapper_iframe.html")
    dst = os.path.join(HERE, "wrapper_out.html")
    html = open(src, encoding="utf-8").read().replace("__CLOUD_HOST__", host)
    open(dst, "w", encoding="utf-8").write(html)
    print("[WRAP] 目标地址 https://%s/report.html" % host)

    ok, msg = run(IMPORT, [dst, "--node-block-id", NODE_ID], "import")
    if not ok:
        print("[FAIL] 导入失败：", msg)
        return 1
    print("[WRAP] 覆盖导入成功")
    ok, msg = run(PUBLISH, ["--node-id", NODE_ID], "publish")
    if not ok:
        print("[FAIL] 发布失败：", msg)
        return 1
    print("[OK] 外壳页已上线：%s（链接不变，之后无需再发布）" % PUB_URL)
    return 0


if __name__ == "__main__":
    sys.exit(main())
