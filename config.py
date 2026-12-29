import os
import secrets


def load_dotenv_manual(env_path: str = ".env") -> None:
    if not os.path.exists(env_path):
        return
    try:
        with open(env_path, "r", encoding="utf-8-sig") as f:
            for raw_line in f:
                line = raw_line.replace("\r", "").strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'").replace("\r", "").strip()
                if k and k not in os.environ:
                    os.environ[k] = v
    except Exception:
        pass


load_dotenv_manual()

BOT_NAME = os.getenv("BOT_NAME", "AXISRA").strip()
BOT_USERNAME = os.getenv("BOT_USERNAME", "axisra_gamebot").strip().lstrip("@")
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
SUPPORT_URL = os.getenv("SUPPORT_URL", "https://t.me/axisra").strip()
PROMO_VIDEO_PATH = os.getenv("PROMO_VIDEO_PATH", "media/axisra_promo_uz.mp4").strip()

TON_WALLET_ADDRESS = os.getenv("TON_WALLET_ADDRESS", "UQD_AXISRA_TON_OFFICIAL_WALLET_99X").strip()
TONAPI_KEY = os.getenv("TONAPI_KEY", "").strip()
CHANNEL_USERNAME = os.getenv("CHANNEL_USERNAME", "@axisrauz").strip()
WEBAPP_URL = (
    os.getenv("WEBAPP_URL", "").strip()
    or os.getenv("RENDER_EXTERNAL_URL", "").strip()
    or "https://axisra.uz"
).rstrip("/")
DB_PATH = os.getenv("DB_PATH", "axisra.db").strip()
PORT = int(os.getenv("PORT", "8000").strip() or "8000")

ADMIN_TG_ID = 6563439963
ADMIN_IDS = {ADMIN_TG_ID}

ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "O_ZINGIZNING_MAXFIY_PAROLINGIZ").strip()

SECRET_KEY = os.getenv("SECRET_KEY", "").strip() or secrets.token_hex(32)

STRICT_TG_AUTH = os.getenv("STRICT_TG_AUTH", "true").strip().lower() in ("1", "true", "yes", "on")
