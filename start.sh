#!/bin/bash
# 手动启动脚本（前台写入日志）。systemd 方式请用 systemd/gwgl.service。
# 注意：不要把任何密钥写进本文件——密钥放在 .env 或系统环境变量中。

cd /opt/gwgl || exit 1

# 若存在 .env 则加载（.env 已被 .gitignore 排除，不会进仓库）
if [ -f .env ]; then
    set -a
    . ./.env
    set +a
fi

exec python3 main.py >> /var/log/gwgl.log 2>&1
