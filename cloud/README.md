# 龙虎榜报表 · 云端自动更新部署说明

目标：日报表由**云服务器**每天自动生成并对外提供，本地电脑关机也不影响；
`https://workbuddy.link/p/Kpi0uhWpQiKXOIH7UQdV9z` 这个链接**保持不变**。

## 原理

```
云服务器（7×24）
  └ 20:30 定时：抓东财龙虎榜 → 算连板 → 补席位/行情 → 开盘啦题材 → 分时
                → 生成 HTML → 原子替换 /var/www/lhb/index.html
                                                    ↓
workbuddy.link 固定外壳页（iframe，只发布一次，永不改动）→ 显示服务器上的报表
```

为什么不能直接发布到 workbuddy.link：发布脚本走的是 WorkBuddy 本机的命名管道认证
（`wb.request` + ticket 校验），云端机器无法调用，只能由外壳页间接引用。

## 一、准备

1. **一台云服务器**：腾讯云 / 阿里云轻量应用服务器，2 核 2G 起，系统选 **Ubuntu 22.04**。
   地域选**国内**（上海 / 广州 / 北京），境外机房抓东财、开盘啦大概率被限流。
   带宽 3~5M 即可（24MB 报表开 gzip 后约 3~5MB）。
2. **免费 https 域名**：用 DuckDNS 的二级域名（`xxx.duckdns.org`）+ Let's Encrypt，
   不花钱也不用备案，见第三节。因为 workbuddy.link 是 https，外壳 iframe 引用 http
   会被浏览器按混合内容拦截，所以这一步不能省。
   - 国内服务器：未备案域名用 80/443 常被云厂商拦，脚本支持改用 **8443** 端口
   - 境外/香港服务器：免备案，直接 443

## 二、上传并部署

```bash
# 本地打包好后上传（把 lhb-cloud.zip 换成实际文件名）
scp lhb-cloud.zip root@你的服务器IP:/root/

ssh root@你的服务器IP
apt-get update && apt-get install -y unzip
unzip -q lhb-cloud.zip -d /root/lhb-cloud
cd /root/lhb-cloud
sudo bash deploy.sh                       # 先只装 IP 版跑通（会自动生成首份报表）
sudo bash setup_https_duckdns.sh 子域名 token [端口]   # 再加 https，见第三节
```

`deploy.sh` 会自动完成：装 python3/curl/nginx → 首次生成报表（3~8 分钟）→ 配 nginx →
装工作日 20:30 定时器。

看到这样的输出就成功了：

```
报表地址： https://报表.你的域名.com/
版本信息： https://报表.你的域名.com/version.json
下次自动： ...
```

## 三、加一个免费 https 域名（不花钱、免备案）

`workbuddy.link` 是 https，外壳页 iframe 只能加载 https 内容，所以服务器需要一个 https 地址。
用 DuckDNS 的免费二级域名 + Let's Encrypt 免费证书即可，不需要买域名：

1. 打开 https://www.duckdns.org ，用 GitHub/Google 登录
2. `subdomain` 填一个不重复的名字，比如 `lhb-abc123`，点 add domain
3. 页面顶部会显示你的 **token**，复制下来
4. 在服务器上执行：

```bash
cd /root/lhb-cloud
sudo bash setup_https_duckdns.sh lhb-abc123 你的token           # 443 端口
# 国内服务器若 80/443 被云厂商按未备案域名拦截，改用 8443：
sudo bash setup_https_duckdns.sh lhb-abc123 你的token 8443
```

脚本会：解析域名到本机 → 用 DNS-01 方式申请证书（不依赖 80 端口）→ 配 nginx https →
装自动续期 → 自检返回 200。

**别忘了在云厂商控制台的「安全组 / 防火墙」里放行对应端口**（443 或 8443），否则外网打不开。

## 四、把 workbuddy.link 换成外壳页

云端跑通、确认 `https://你的域名/report.html` 能正常打开后，回到本地这台机器，
把外壳页发布到同一个资料库节点（链接不变）：

```bash
python cloud/sync_wrapper.py https://你的域名
```

它会把 `wrapper_iframe.html` 里的 `__CLOUD_HOST__` 替换成你的域名，覆盖导入节点
`Kpi0uhWpQiKXOIH7UQdV9z` 并重新发布。**这一步只做一次**，以后不用再管。

完成后：
- `https://workbuddy.link/p/Kpi0uhWpQiKXOIH7UQdV9z` → 外壳页 → 云端报表
- 内容每天 20:30 由服务器自动更新，本地无需开机

## 五、本地每日自动化怎么办

云端接管后，本地的「龙虎榜报表每日自动更新」自动化**建议停用**，
否则它会每天把完整报表重新发布到同一个节点，把外壳页覆盖掉。

如果还想保留一份本地副本：把自动化 prompt 改成
`python update.py --skip-sync`（只生成本地文件，不发布）。

## 六、日常运维

```bash
systemctl list-timers lhb.timer          # 看下次运行时间
systemctl start lhb.service              # 手动跑一次
journalctl -u lhb.service -n 80 --no-pager   # 看运行日志
tail -f /opt/lhb/run_$(date +%Y%m%d).log     # 看当天详细输出
curl -s https://你的域名/version.json         # 看数据截止日与生成时间
```

`version.json` 形如：

```json
{"build":"2026-11-05 20:41:12","first":"2025-10-15","last":"2026-11-05","days":258,"stocks":200}
```

`last` 不是最近交易日，说明当天抓取失败（东财接口波动 / 网络问题），重跑一次即可。

## 七、已知限制

| 项 | 说明 |
|---|---|
| 集合竞价 9:20-9:26 | 数据源本身没有（开盘啦分时从 09:30 起），本地云端都一样 |
| 分时历史缺口 | 缓存已随包带过去，历史回填仍在服务器后台慢慢补 |
| 备案 | 国内服务器绑定域名提供 80/443 服务需备案；无备案用 IP + 端口也能跑 |
| 单点故障 | 服务器挂了报表就停，建议开云监控或每周看一眼 version.json |
