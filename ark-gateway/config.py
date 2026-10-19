"""ark-gateway 配置加载（与 ark-api/db.py 同风格：手写 .env 解析，无 python-dotenv）。

优先级：真实环境变量 > ark-gateway/.env > default。
密钥类（ARK_GATEWAY_TOKEN / ARK_PLAN_KEY / MIMO_TOKEN）只活在本文件与调用链内存里，
不入库、不入日志（审计表只落哈希）。
"""
import os
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parent / ".env"


def _load_env_file() -> dict[str, str]:
    out: dict[str, str] = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, _, value = line.partition("=")
                out[key.strip()] = value.strip()
    return out


_FILE_ENV = _load_env_file()


def get_env(key: str, default: str | None = None) -> str | None:
    if key in os.environ:
        return os.environ[key]
    if key in _FILE_ENV:
        return _FILE_ENV[key]
    return default


def get_float(key: str, default: float) -> float:
    raw = get_env(key)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def get_int(key: str, default: int) -> int:
    raw = get_env(key)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def get_bool(key: str, default: bool) -> bool:
    raw = get_env(key)
    if raw is None or raw == "":
        return default
    return raw.lower() in ("on", "true", "1", "yes")
