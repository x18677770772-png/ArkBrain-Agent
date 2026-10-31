"""ark-gateway 配置加载（与 ark-api/db.py 同风格：手写 .env 解析，无 python-dotenv）。

优先级：真实环境变量 > ark-gateway/.env > default。
密钥类（ARK_GATEWAY_TOKEN / ARK_PLAN_KEY / MIMO_TOKEN）只活在本文件与调用链内存里，
不入库、不入日志（审计表只落哈希）。
单价类（*_PRICE_IN/OUT）走 get_price + validate_prices：拒绝负值/nan/inf，启动 fail-fast。
"""
import math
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


# 六项 provider 单价（元/百万 token）：启动校验清单（百川海纳计划免费额度暂按 0 计，2026-10-31）
PRICE_KEYS = (("ARK_PRICE_IN", 4.0), ("ARK_PRICE_OUT", 16.0),
              ("MIMO_PRICE_IN", 4.0), ("MIMO_PRICE_OUT", 16.0),
              ("BAICHUAN_PRICE_IN", 0.0), ("BAICHUAN_PRICE_OUT", 0.0))


def get_price(key: str, default: float) -> float:
    """单价读取：必须为非负有限数，否则抛错（fail-fast，拒绝 nan/inf/负值/非数字）。"""
    raw = get_env(key)
    if raw is None or raw == "":
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(
            f"{key}={raw!r} 不是合法数字（单价配置 fail-fast，拒绝静默回退默认值）") from None
    if not math.isfinite(value) or value < 0:
        raise ValueError(
            f"{key}={raw!r} 必须是非负有限数（拒绝 nan/inf/负值，单价配置 fail-fast）")
    return value


def validate_prices() -> None:
    """启动时校验四项单价（app.py lifespan 调用）：任一非法即抛错，拒绝带病启动。"""
    for key, default in PRICE_KEYS:
        get_price(key, default)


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
