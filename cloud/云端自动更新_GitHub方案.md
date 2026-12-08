# 龙虎榜报表 · 纯云端自动更新（GitHub Actions 免费方案）

目标：**电脑关机也能每天自动更新**，不需要服务器、不花钱。
保留原链接：`https://workbuddy.link/p/Kpi0uhWpQiKXOIH7UQdV9z`

---

## 一、原理（为什么这样做）

```
GitHub 服务器（每天 20:35 自动跑，7×24）
  └ 抓数据 → 生成报表 → 发布到 GitHub Pages（免费托管）
                                    ↓
workbuddy.link 固定外壳页（自动跳转到 GitHub Pages，只发布一次）
```

**为什么不能直接让云端发布到 workbuddy.link**：该发布走的是本机 WorkBuddy 的命名管道认证，
云端机器调不到。所以用「外壳页跳转」间接引用——外壳页只发布一次，之后内容由 GitHub 每天更新，
本机再也不用开机。

> **重要（踩过的坑）**：资料库发布通道会给 HTML 产物强制加 CSP `frame-src 'self'`，
> **禁止 iframe 加载跨源页面**。所以外壳页**不能用 `<iframe>`**（会白屏并报错），
> 必须用 `location.replace()` 做导航跳转；顶层导航不受 `frame-src` 限制。
> 已用无头浏览器实测：跳转后地址栏仍是原链接，页面正常显示云端报表。

已实测：东财、同花顺、开盘啦接口从公网（含境外）均可访问，脚本无第三方依赖（纯标准库 + curl）。
云端用 `--cloud` 模式只跑「增量更新 + 开盘啦题材 + 生成报表」三步，实测 **1.3 分钟**出报，
跳过的行情快照/分时是增强项（报表里的实时行情由浏览器直连腾讯接口，不受影响）。

### 云端轻量版（重要）

GitHub Pages 在国内实测大文件会被限速到 **约 37KB/s**：完整报表 25MB（gzip 6.5MB）
要下载 3 分钟以上，浏览器在数据脚本下载完之前只渲染出框架，表格全空 —— 表现为「没有数据」。

因此 `update.py --publish-dir` 会调用 `slim_report.py` 生成**轻量版**：
- 只保留最近 **20 个交易日**的逐日明细，删掉窗口内无记录的席位，数值压缩、紧凑序列化；
- 文件从 25MB 降到 **约 2.6MB（gzip 约 700KB）**，实测下载 **1.2 秒**；
- 页面先显示「正在加载报表数据…」遮罩，数据就绪后自动移除；
- `version.json` 增加 `slim_days: 20` 标记；`days` 仍是完整数据窗口（281 天）。

本地 `龙虎榜游资席位追踪.html` 仍是**完整 281 天**报表，不受影响。
需要全量历史时看本地文件即可；天数可用环境变量 `LHB_SLIM_DAYS` 调整。

---

## 二、一次性部署（约 15 分钟，做完永久自动）

### 1. 建一个公开的 GitHub 仓库

- 登录 https://github.com → New repository
- 名称随意，如 `lhb-report`
- 可见性选 **Public**（私有仓库的 GitHub Pages 需付费；本项目数据都是公开市场数据）
- **不要**勾选初始化 README / .gitignore（保持空仓库）

### 2. 把本地项目推上去

在本目录（`D:\WorkBuddy资料\股票`）执行，把地址换成你的仓库：

```bash
git init
git add -A
git commit -m "init: 龙虎榜报表"
git branch -M main
git remote add origin https://github.com/你的用户名/lhb-report.git
git push -u origin main
```
> 首次推送约 84MB，稍慢。若提示要登录，用 GitHub 用户名 + Personal Access Token 作密码
> （Settings → Developer settings → Tokens，勾 `repo` 权限）。

### 3. 开启 GitHub Pages

仓库 → **Settings → Pages** → Source 选 **GitHub Actions**（不是 "Deploy from a branch"）。

### 4. 手动跑一次，确认成功

仓库 → **Actions** → 左侧「龙虎榜日报表」 → 右侧 **Run workflow** → 绿色按钮。
约 5~10 分钟后，`build` 和 `deploy` 两个任务都打勾即成功。

访问 `https://你的用户名.github.io/lhb-report/report.html` 能看到报表就对了。

### 5. 把 workbuddy.link 换成外壳页（关键最后一步）

回到这台电脑（只需联一次网），执行：

```bash
python cloud/sync_wrapper.py 你的用户名.github.io/lhb-report
```

它会把跳转式外壳页发布到原链接，之后：
- `https://workbuddy.link/p/Kpi0uhWpQiKXOIH7UQdV9z` → 外壳页 → 自动跳转 → GitHub 上的报表
- 内容每天 20:35 由 GitHub 自动更新，**电脑关机也不影响**

> 脚本每次会重新生成 `cloud/wrapper_out.html` 并覆盖导入、重新发布，
> 所以改了云端地址或外壳页模板后，重跑一次这条命令即可。
> 已发布的旧版本会被浏览器缓存，若看到「文件已删除 / 页面无法访问」，
> **Ctrl+F5 强制刷新**或用无痕窗口打开即可。

---

## 三、日常运维

| 做什么 | 怎么做 |
|---|---|
| 看有没有成功 | 仓库 Actions 页，最近一次 run 是否绿勾 |
| 手动补跑一次 | Actions → Run workflow |
| 看数据截止日 | 访问 `https://你的用户名.github.io/lhb-report/version.json` |
| 改抓取时间 | 编辑 `.github/workflows/daily.yml` 里的 `cron`（UTC 时间，北京 20:35 = UTC 12:35） |

`version.json` 里的 `last` 不是最近交易日，说明当天抓取失败（接口波动），手动 Run 一次即可。

---

## 四、已知限制（务必了解）

| 项 | 说明 |
|---|---|
| 线上数据范围 | 云端轻量版只含**最近 20 个交易日**明细；完整 281 天在本地 `龙虎榜游资席位追踪.html`。改 `LHB_SLIM_DAYS` 可调，但越大下载越慢 |
| 时效 | GitHub Actions 的定时任务可能延迟几分钟到半小时，偶尔高峰期跳过；错过可手动 Run 或等次日 |
| 数据公开 | 仓库是 Public，数据（龙虎榜原始数据）所有人可见。若要私有，需改用付费云服务器方案 |
| 抓取稳定性 | 境外 IP 访问国内财经接口，个别时段可能限流；失败会自动重试，但仍建议偶尔看一眼 Actions |
| 集合竞价 9:20-9:26 | 数据源本身没有，云端和本地一样 |
| 60 天无活动 | GitHub 会自动停用定时任务；本项目每天推送 data 分支，天然保持活跃，不会触发 |

---

## 五、如果哪天想回滚到本机方案

本地计划任务（`龙虎榜报表每日更新` / `开机补跑`）和 WorkBuddy 兜底自动化在切换云端时
已**全部停用**（_DISABLED / PAUSED，可恢复）。原因是它们每天会把完整报表重新发布到同一链接，
覆盖掉跳转式外壳页。停掉云端后：把两个计划任务和自动化开回来，
再执行一次 `python sync_library.py` 即可把完整报表重新发布回原链接，恢复本机更新模式。
