#!/usr/bin/env bash
# 龙虎榜报表 · 云服务器一键部署（Ubuntu 20.04+ / Debian 11+，国内机房）
#
# 用法：
#   sudo bash deploy.sh                       # 仅 IP 访问（http），先跑通
#   sudo bash deploy.sh report.abc.com        # 绑定域名并自动申请 https 证书（推荐，iframe 外壳必须用 https）
#
set -euo pipefail

APP_DIR=/opt/lhb
WEB_DIR=/var/www/lhb
DOMAIN=${1:-}
HERE=$(cd "$(dirname "$0")" && pwd)

echo "== 1/7 安装依赖 =="
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 curl nginx tzdata >/dev/null
if [ -n "$DOMAIN" ]; then
  apt-get install -y -qq certbot python3-certbot-nginx >/dev/null
fi
timedatectl set-timezone Asia/Shanghai || true

echo "== 2/7 部署文件到 $APP_DIR =="
mkdir -p "$APP_DIR" "$WEB_DIR"
[ "$HERE" != "$APP_DIR" ] && cp -a "$HERE"/. "$APP_DIR"/
chmod +x "$APP_DIR/run_daily.sh" 2>/dev/null || true

echo "== 3/7 首次生成（约 3~8 分钟）=="
cd "$APP_DIR"
/usr/bin/python3 update.py --skip-sync --publish-dir "$WEB_DIR" || {
  echo
  echo "!! 首次生成失败。请先确认能访问："
  echo "   curl -sI https://datacenter-web.eastmoney.com | head -1"
  echo "   curl -sI https://apphwhq.longhuvip.com | head -1"
  exit 1
}

echo "== 4/7 配置 nginx =="
SN=${DOMAIN:-_}
cat > /etc/nginx/sites-available/lhb <<NGINX
server {
    listen 80;
    server_name $SN;
    root $WEB_DIR;
    index index.html;

    gzip on;
    gzip_comp_level 5;
    gzip_min_length 1024;
    gzip_types text/html text/css application/javascript application/json;

    location = /index.html  { add_header Cache-Control "no-cache, must-revalidate"; }
    location = /report.html { add_header Cache-Control "no-cache, must-revalidate"; }
    location = /version.json { add_header Cache-Control "no-cache"; }

    location / { try_files \$uri \$uri/ /index.html; }
}
NGINX
ln -sf /etc/nginx/sites-available/lhb /etc/nginx/sites-enabled/lhb
rm -f /etc/nginx/sites-enabled/default
nginx -t && systemctl reload nginx && systemctl enable nginx >/dev/null 2>&1 || true

if [ -n "$DOMAIN" ]; then
  echo "== 5/7 申请 https 证书 =="
  certbot --nginx -d "$DOMAIN" --non-interactive --agree-tos -m "admin@$DOMAIN" --redirect || \
    echo "!! 证书申请失败：请确认域名已解析到本机、80 端口可访问，然后重跑：certbot --nginx -d $DOMAIN"
else
  echo "== 5/7 跳过 https（未提供域名）=="
  echo "   注意：workbuddy.link 是 https，iframe 引用 http 会被浏览器拦截。"
  echo "   想保持链接外观请绑域名后重跑本脚本。"
fi

echo "== 6/7 配置定时任务（工作日 20:30 Asia/Shanghai）=="
cat > /etc/systemd/system/lhb.service <<UNIT
[Unit]
Description=Longhubang report daily build
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
WorkingDirectory=$APP_DIR
ExecStart=/bin/bash $APP_DIR/run_daily.sh
TimeoutStartSec=3600
Nice=10
UNIT

cat > /etc/systemd/system/lhb.timer <<UNIT
[Unit]
Description=Run longhubang report build on weekdays 20:30

[Timer]
OnCalendar=Mon..Fri *-*-* 20:30:00 Asia/Shanghai
Persistent=true
RandomizedDelaySec=60

[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl enable --now lhb.timer >/dev/null
systemctl enable lhb.service >/dev/null 2>&1 || true

echo "== 7/7 完成 =="
PUB=${DOMAIN:-$(curl -s --max-time 5 ifconfig.me || echo "<服务器IP>")}
SCHEME=$([ -n "$DOMAIN" ] && echo https || echo http)
echo
echo "报表地址： $SCHEME://$PUB/"
echo "版本信息： $SCHEME://$PUB/version.json"
echo "下次自动： $(systemctl list-timers lhb.timer --no-pager | sed -n 2p)"
echo
echo "手动跑一次： systemctl start lhb.service && journalctl -u lhb.service -f"
echo "查看日志：   tail -f $APP_DIR/run_\$(date +%Y%m%d).log"
