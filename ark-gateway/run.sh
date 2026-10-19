#!/usr/bin/env bash
# ark-gateway 启动脚本 —— env -i 干净环境 + 钉死 /usr/bin/python3（3.11 自带 asyncpg；
# PATH 里 hermes venv 3.13 无 asyncpg，禁用）。
# 依赖顺序：PG 容器 arkbrain-pg(5433) → 本服务(3725, 仅 127.0.0.1)
set -euo pipefail
cd "$(dirname "$0")"
exec env -i \
  PATH=/usr/bin:/bin \
  HOME="${HOME:-/root}" \
  /usr/bin/python3 -m uvicorn app:app --host 127.0.0.1 --port 3725
