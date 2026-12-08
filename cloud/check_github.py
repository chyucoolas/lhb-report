# -*- coding: utf-8 -*-
"""龙虎榜报表云端部署自检：确认 GitHub 仓库 / Actions / Pages 是否就绪。

用法：
    python cloud/check_github.py 用户名/仓库名
    python cloud/check_github.py https://github.com/用户名/仓库名

无需登录，只读公开仓库信息。输出每项检查结果和下一步该做什么。
"""
import json
import re
import sys
import urllib.error
import urllib.request

UA = {"User-Agent": "lhb-deploy-check", "Accept": "application/vnd.github+json"}
OK, NO, WARN = "[OK]  ", "[缺失]", "[注意]"


def parse_repo(s):
    s = s.strip().rstrip("/")
    s = re.sub(r"^https?://(www\.)?github\.com/", "", s)
    s = re.sub(r"\.git$", "", s)
    s = s.replace("git@github.com:", "")
    parts = [p for p in s.split("/") if p]
    if len(parts) != 2:
        raise ValueError("无法解析仓库地址：%s（应形如 用户名/仓库名）" % s)
    return parts[0], parts[1]


def get(url, timeout=20):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")


def jget(path):
    return json.loads(get("https://api.github.com" + path))


def main():
    if len(sys.argv) < 2:
        print("用法: python cloud/check_github.py 用户名/仓库名")
        return 2
    try:
        owner, repo = parse_repo(sys.argv[1])
    except ValueError as e:
        print(e)
        return 2
    if not re.match(r"^[A-Za-z0-9_.-]+$", owner) or not re.match(r"^[A-Za-z0-9_.-]+$", repo):
        print("仓库地址含非法字符（GitHub 只允许字母、数字、-、_、.）：%s/%s" % (owner, repo))
        return 2

    full = "%s/%s" % (owner, repo)
    print("=== 部署自检：%s ===" % full)
    issues = []

    # 1. 仓库基本状态
    try:
        info = jget("/repos/" + full)
        vis = "私有" if info.get("private") else "公开"
        print("%s 仓库可访问 | %s | 默认分支 %s | 大小 %s KB | 最近推送 %s"
              % (OK if not info.get("private") else WARN,
                 vis, info.get("default_branch"), info.get("size"), info.get("pushed_at")))
        if info.get("private"):
            issues.append("仓库是私有的：免费版 GitHub Pages 需要公开仓库（Settings → 改成 Public）")
    except Exception as e:
        print("%s 仓库不可访问：%s" % (NO, e))
        issues.append("仓库不存在 / 未公开 / 地址填错，请核对后重新发我")
        _summary(issues)
        return 1

    # 2. workflow 文件是否已推送
    try:
        wf = jget("/repos/%s/contents/.github/workflows/daily.yml" % full)
        print("%s 定时任务文件已上传（daily.yml，%s 字节）" % (OK, wf.get("size", "?")))
    except Exception:
        print("%s 没找到 .github/workflows/daily.yml" % NO)
        issues.append("代码未推送完整，需要重新 push")

    # 3. 最近的工作流运行记录
    try:
        runs = jget("/repos/%s/actions/workflows/daily.yml/runs?per_page=3" % full)
        rs = runs.get("workflow_runs", [])
        if not rs:
            print("%s 还没有任何运行记录 —— 去 Actions 页手动点「Run workflow」跑一次" % WARN)
            issues.append("尚未运行过工作流：Actions → 龙虎榜日报表 → Run workflow")
        else:
            for r in rs:
                print("%s 运行 #%s | %s / %s | %s"
                      % (OK if r.get("conclusion") == "success" else WARN,
                         r.get("run_number"), r.get("status"), r.get("conclusion"),
                         r.get("created_at")))
            if rs[0].get("conclusion") != "success":
                issues.append("最近一次运行未成功：点开该次运行看红色步骤的日志")
    except Exception as e:
        print("%s 读取运行记录失败：%s" % (WARN, e))

    # 4. Pages 实际产出
    host = ("%s.github.io/%s" % (owner.lower(), repo)).rstrip("/")
    try:
        v = get("https://%s/version.json" % host, timeout=30)
        print("%s GitHub Pages 已上线：https://%s/version.json → %s" % (OK, host, v.strip()[:160]))
    except Exception as e:
        print("%s Pages 页面还打不开（https://%s/version.json）：%s" % (NO, host, e))
        issues.append("Pages 未生效：仓库 Settings → Pages → Build and deployment 的 Source 选「GitHub Actions」；"
                      "然后重新 Run 一次工作流")

    # 5. 报表内容
    try:
        h = get("https://%s/report.html" % host, timeout=60)
        m = re.search(r"const BUILD = '([^']+)'", h)
        print("%s 报表可访问 | %s 字符 | BUILD %s | 含 2026-12-08: %s"
              % (OK, len(h), m.group(1) if m else "未找到", "2026-12-08" in h))
        if not h.rstrip().endswith("</html>"):
            issues.append("报表文件不完整，可能是部署中断")
    except Exception as e:
        print("%s 报表还读不到：%s" % (NO, e))

    _summary(issues)
    return 0 if not issues else 1


def _summary(issues):
    print("\n=== 结论 ===")
    if not issues:
        print("全部就绪 ✅ 下一步：在这台电脑上执行")
        print("    python cloud/sync_wrapper.py %s.github.io/<仓库名>" % "<用户名>")
        print("把 workbuddy.link 的固定链接换成外壳页，之后本机不用开机。")
    else:
        for i, s in enumerate(issues, 1):
            print("%d. %s" % (i, s))


if __name__ == "__main__":
    sys.exit(main())
