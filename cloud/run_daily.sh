#!/usr/bin/env bash
# 云端每日任务入口：抓数据 → 生成报表 → 原子替换 nginx 目录下的 index.html
# 不调用 sync_library.py（该步骤依赖 WorkBuddy 本机进程认证，云端不可用）
set -uo pipefail
cd "$(dirname "$0")"
export PYTHONIOENCODING=utf-8 PYTHONUTF8=1
LOG=run_$(date +%Y%m%d).log
/usr/bin/python3 -u update.py --skip-sync --publish-dir /var/www/lhb 2>&1 | tee -a "$LOG"
# 只保留最近 14 天日志
find . -maxdepth 1 -name 'run_*.log' -mtime +14 -delete 2>/dev/null || true
