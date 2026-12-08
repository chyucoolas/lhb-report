#!/usr/bin/env bash
# 给报表服务器加一个免费 https 域名（DuckDNS + Let's Encrypt），不花钱、免备案。
#
# 用法：
#   sudo bash setup_https_duckdns.sh <子域名> <duckdns-token> [端口，默认443]
# 例：
#   sudo bash setup_https_duckdns.sh lhb-abc123 1f2e3d4c-.... 8443
#
# 前置：先在 https://www.duckdns.org 用 GitHub/Google 登录，随便填个子域名（如 lhb-abc123）
#       页面顶部会显示你的 token。
set -euo pipefail

SUB=${1:?用法: bash setup_https_duckdns.sh <子域名> <token> [端口]}
TOKEN=${2:?缺少 duckdns token}
PORT=${3:-443}
DOMAIN="$SUB.duckdns.org"
APP_DIR=/opt/lhb
WEB_DIR=/var/www/lhb

echo "== 1/6 校验 token 并解析域名 =="
RESP=$(curl -s --max-time 10 "https://www.duckdns.org/update?domains=$SUB&token=$TOKEN&ip=")
[ "$RESP" = "OK" ] || { echo "!! DuckDNS 返回：$RESP（token 或子域名不对）"; exit 1; }
IP=$(curl -s --max-time 8 ifconfig.me)
curl -s --max-time 10 "https://www.duckdns.org/update?domains=$SUB&token=$TOKEN&ip=$IP" >/dev/null
echo "   $DOMAIN → $IP"
for i in $(seq 1 10); do
  got=$(getent hosts "$DOMAIN" | awk '{print $1; exit}' || true)
  [ "$got" = "$IP" ] && break
  sleep 5
done
[ "${got:-}" = "$IP" ] || echo "   ! 解析尚未生效（当前 ${got:-无}），继续尝试申请证书"

echo "== 2/6 写 DNS-01 钩子 =="
cat > "$APP_DIR/duckdns-auth.sh" <<EOS
#!/bin/bash
curl -s --max-time 15 "https://www.duckdns.org/update?domains=$SUB&token=$TOKEN&txt=\$CERTBOT_VALIDATION&clear=false" >/dev/null
sleep 40
EOS
cat > "$APP_DIR/duckdns-clean.sh" <<EOS
#!/bin/bash
curl -s --max-time 15 "https://www.duckdns.org/update?domains=$SUB&token=$TOKEN&txt=null&clear=true" >/dev/null
EOS
chmod +x "$APP_DIR"/duckdns-*.sh

echo "== 3/6 安装 certbot 并申请证书（DNS 验证，无需 80 端口）=="
export DEBIAN_FRONTEND=noninteractive
apt-get install -y -qq certbot >/dev/null
certbot certonly --manual --preferred-challenges dns \
  --manual-auth-hook "$APP_DIR/duckdns-auth.sh" \
  --manual-cleanup-hook "$APP_DIR/duckdns-clean.sh" \
  -d "$DOMAIN" --agree-tos -m "admin@$DOMAIN" --non-interactive || {
    echo "!! 证书申请失败。常见原因：TXT 传播慢（等 2 分钟重跑）、或服务器出网被限。"; exit 1; }

echo "== 4/6 配置 nginx（端口 $PORT）=="
SN=$([ "$PORT" = "443" ] && echo "" || echo ":$PORT")
cat > /etc/nginx/sites-available/lhb-ssl <<NGINX
server {
    listen $PORT ssl;
    server_name $DOMAIN;
    root $WEB_DIR;
    index index.html;

    ssl_certificate     /etc/letsencrypt/live/$DOMAIN/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/$DOMAIN/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;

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
ln -sf /etc/nginx/sites-available/lhb-ssl /etc/nginx/sites-enabled/lhb-ssl
nginx -t && systemctl reload nginx

echo "== 5/6 续期后自动重载 nginx =="
mkdir -p /etc/letsencrypt/renewal-hooks/deploy
cat > /etc/letsencrypt/renewal-hooks/deploy/reload-nginx.sh <<'EOS'
#!/bin/bash
systemctl reload nginx
EOS
chmod +x /etc/letsencrypt/renewal-hooks/deploy/reload-nginx.sh
systemctl enable --now certbot.timer >/dev/null 2>&1 || true

echo "== 6/6 自检 =="
sleep 2
CODE=$(curl -sk -o /dev/null -w '%{http_code}' "https://$DOMAIN$SN/version.json" || true)
echo "   https://$DOMAIN$SN/version.json → HTTP $CODE"
[ "$CODE" = "200" ] || echo "   ! 若非 200：请检查云厂商安全组/防火墙是否放行 $PORT 端口"

echo
echo "完成。云端报表地址： https://$DOMAIN$SN/report.html"
echo "下一步（在本地这台机器执行）："
echo "   python cloud/sync_wrapper.py $DOMAIN$SN"
