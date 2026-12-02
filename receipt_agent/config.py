"""從 .env 讀設定。用 dotenv_values 而不是 load_dotenv，token 不會進入子程序的環境變數。"""
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Config:
    token: str = field(repr=False)
    channel_id: int
    model: str
    data_dir: Path
    daily_limit: int


def load_config() -> Config:
    env = dotenv_values(ROOT / ".env", encoding="utf-8-sig")
    missing = [k for k in ("DISCORD_TOKEN", "CHANNEL_ID") if not env.get(k)]
    if missing:
        raise SystemExit(f".env 缺少：{', '.join(missing)}（請參考 .env.example）")
    try:
        channel_id = int(env["CHANNEL_ID"])
        daily_limit = int(env.get("DAILY_LIMIT") or 20)
    except ValueError:
        raise SystemExit(".env 的 CHANNEL_ID 和 DAILY_LIMIT 必須是數字")
    return Config(
        token=env["DISCORD_TOKEN"],
        channel_id=channel_id,
        model=env.get("CLAUDE_MODEL") or "haiku",
        data_dir=(ROOT / (env.get("DATA_DIR") or "./data")).resolve(),
        daily_limit=daily_limit,
    )
