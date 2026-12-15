"""站点配置：所有密钥只从环境变量读取，不写入代码。"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import secrets
from pathlib import Path
from zoneinfo import ZoneInfo

BASE_DIR = Path(__file__).resolve().parent.parent

try:
    from dotenv import load_dotenv

    load_dotenv(BASE_DIR / ".env", override=False)
except Exception:
    pass

DATA_DIR = BASE_DIR / "data"
WEB_DIR = BASE_DIR / "web"
DB_PATH = Path(os.environ.get("MC_DB_PATH", str(DATA_DIR / "site.db")))


def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _secret_key() -> str:
    """生产环境必须显式设置 SECRET_KEY；本地开发自动生成并落盘一次。"""
    key = os.environ.get("SECRET_KEY", "").strip()
    if key:
        return key
    dev_file = DATA_DIR / ".dev_secret"
    if dev_file.exists():
        return dev_file.read_text(encoding="utf-8").strip()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    key = secrets.token_urlsafe(48)
    dev_file.write_text(key, encoding="utf-8")
    return key


SECRET_KEY = _secret_key()
DEV_MODE = _env_flag("MC_DEV_MODE", default=False)
PUBLIC_ACCESS = _env_flag("MC_PUBLIC_ACCESS", default=False)
AUTO_UPDATE = _env_flag("MC_AUTO_UPDATE", default=True)
AUTO_UPDATE_TIMES = [
    t.strip() for t in os.environ.get("MC_AUTO_UPDATE_TIMES", "ET:18:30,17:30").split(",") if t.strip()
]
COOKIE_SECURE = _env_flag("MC_COOKIE_SECURE", default=False)
SESSION_TTL_HOURS = int(os.environ.get("MC_SESSION_TTL_HOURS", "24"))
CODE_TTL_SECONDS = int(os.environ.get("MC_CODE_TTL_SECONDS", "600"))
CODE_MAX_ATTEMPTS = int(os.environ.get("MC_CODE_MAX_ATTEMPTS", "5"))
CODE_COOLDOWN_SECONDS = int(os.environ.get("MC_CODE_COOLDOWN_SECONDS", "60"))

RESEND_API_KEY = os.environ.get("RESEND_API_KEY", "").strip()
RESEND_FROM_EMAIL = os.environ.get("RESEND_FROM_EMAIL", "").strip()
RESEND_API_URL = os.environ.get("RESEND_API_URL", "https://api.resend.com/emails").strip()

PADDLE_API_KEY = os.environ.get("PADDLE_API_KEY", "").strip()
PADDLE_VENDOR_ID = os.environ.get("PADDLE_VENDOR_ID", "").strip()
PADDLE_ENV = os.environ.get("PADDLE_ENV", "sandbox").strip().lower()
PADDLE_PRICE_ID_CNY = os.environ.get("PADDLE_PRICE_ID_CNY", "").strip()
PADDLE_PRICE_ID_USD = os.environ.get("PADDLE_PRICE_ID_USD", "").strip()
PADDLE_WEBHOOK_SECRET = os.environ.get("PADDLE_WEBHOOK_SECRET", "").strip()
SITE_BASE_URL = os.environ.get("SITE_BASE_URL", "http://127.0.0.1:8765").strip().rstrip("/")

PRICE_CNY_PER_YEAR = int(os.environ.get("MC_PRICE_CNY", "99"))
PRICE_USD_PER_YEAR = int(os.environ.get("MC_PRICE_USD", "14"))

FEISHU_PUSH_ENABLED = _env_flag("FEISHU_PUSH_ENABLED", default=False)
FEISHU_PUSH_TIMES = [
    t.strip() for t in os.environ.get("FEISHU_PUSH_TIMES", "ET:18:40").split(",") if t.strip()
]
FEISHU_PUSH_LANG = os.environ.get("FEISHU_PUSH_LANG", "zh").strip().lower() or "zh"
FEISHU_PUSH_DEDUP = _env_flag("FEISHU_PUSH_DEDUP", default=True)
FEISHU_APP_ID = os.environ.get("FEISHU_APP_ID", "").strip()
FEISHU_APP_SECRET = os.environ.get("FEISHU_APP_SECRET", "").strip()
FEISHU_WEBHOOK_URL = os.environ.get("FEISHU_WEBHOOK_URL", "").strip()
FEISHU_WEBHOOK_SECRET = os.environ.get("FEISHU_WEBHOOK_SECRET", "").strip()
FEISHU_RECEIVE_ID = os.environ.get("FEISHU_RECEIVE_ID", "").strip()
FEISHU_RECEIVE_ID_TYPE = os.environ.get("FEISHU_RECEIVE_ID_TYPE", "chat_id").strip() or "chat_id"


FEISHU_SETTINGS_PATH = DATA_DIR / "feishu_settings.json"
TZ_SHANGHAI = ZoneInfo("Asia/Shanghai")
TZ_NEW_YORK = ZoneInfo("America/New_York")
_SLOT_RE = re.compile(r"^(?:(ET|CN)\s*:\s*)?([01]\d|2[0-3]):([0-5]\d)$", re.I)


def _normalize_times(raw: object) -> list[str]:
    if isinstance(raw, list):
        items = [str(x).strip() for x in raw if str(x).strip()]
    else:
        items = [t.strip() for t in str(raw or "").replace("，", ",").split(",") if t.strip()]
    valid: list[str] = []
    for item in items:
        m = _SLOT_RE.match(item)
        if not m:
            continue
        tz_tag = (m.group(1) or "").upper()
        hhmm = f"{m.group(2)}:{m.group(3)}"
        norm = f"ET:{hhmm}" if tz_tag == "ET" else hhmm
        if norm not in valid:
            valid.append(norm)
    return valid


def match_schedule_slots(slots: list[str], now_utc: dt.datetime | None = None) -> list[str]:
    """返回当前分钟命中的定时槽唯一 ID（支持北京时间 HH:MM 与美东自动夏/冬令时 ET:HH:MM）。"""
    now_u = now_utc or dt.datetime.now(dt.timezone.utc)
    now_cn = now_u.astimezone(TZ_SHANGHAI)
    now_et = now_u.astimezone(TZ_NEW_YORK)
    hits: list[str] = []
    for slot in _normalize_times(slots):
        if slot.startswith("ET:"):
            hhmm = slot[3:]
            if now_et.strftime("%H:%M") == hhmm:
                hits.append(f"ET:{now_et.strftime('%Y-%m-%d')} {hhmm}")
        else:
            if now_cn.strftime("%H:%M") == slot:
                hits.append(f"CN:{now_cn.strftime('%Y-%m-%d')} {slot}")
    return hits


def describe_schedule_slots(slots: list[str], now_utc: dt.datetime | None = None) -> dict:
    """将时间槽换算为当前美东时制（EST/EDT）下的北京时间，供页面展示与健康检查。"""
    now_u = now_utc or dt.datetime.now(dt.timezone.utc)
    now_et = now_u.astimezone(TZ_NEW_YORK)
    dst_offset = now_et.dst()
    is_dst = bool(dst_offset and dst_offset.total_seconds() > 0)
    tz_abbr = now_et.tzname() or ("EDT" if is_dst else "EST")
    items: list[dict] = []
    for slot in _normalize_times(slots):
        if slot.startswith("ET:"):
            hh, mm = map(int, slot[3:].split(":"))
            et_dt = now_et.replace(hour=hh, minute=mm, second=0, microsecond=0)
            cn_dt = et_dt.astimezone(TZ_SHANGHAI)
            items.append({
                "slot": slot,
                "tz": tz_abbr,
                "beijing_time": cn_dt.strftime("%H:%M"),
            })
        else:
            items.append({
                "slot": slot,
                "tz": "CST",
                "beijing_time": slot,
            })
    return {
        "us_dst": is_dst,
        "us_tz": tz_abbr,
        "slots": items,
    }


def _mask_secret(val: str, head: int = 4, tail: int = 4) -> str:
    if not val:
        return ""
    if len(val) <= head + tail:
        return "*" * len(val)
    return f"{val[:head]}****{val[-tail:]}"


def get_feishu_settings() -> dict:
    """读取当前生效的飞书配置：data/feishu_settings.json 覆盖环境变量默认值。"""
    base = {
        "enabled": FEISHU_PUSH_ENABLED,
        "times": _normalize_times(FEISHU_PUSH_TIMES) or ["ET:18:40"],
        "lang": FEISHU_PUSH_LANG if FEISHU_PUSH_LANG in {"zh", "en"} else "zh",
        "dedup": FEISHU_PUSH_DEDUP,
        "app_id": FEISHU_APP_ID,
        "app_secret": FEISHU_APP_SECRET,
        "webhook_url": FEISHU_WEBHOOK_URL,
        "webhook_secret": FEISHU_WEBHOOK_SECRET,
        "receive_id": FEISHU_RECEIVE_ID,
        "receive_id_type": FEISHU_RECEIVE_ID_TYPE if FEISHU_RECEIVE_ID_TYPE in {"chat_id", "open_id", "user_id"} else "chat_id",
    }
    if FEISHU_SETTINGS_PATH.is_file():
        try:
            saved = json.loads(FEISHU_SETTINGS_PATH.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                if "enabled" in saved:
                    base["enabled"] = bool(saved["enabled"])
                if "times" in saved:
                    norm = _normalize_times(saved["times"])
                    if norm:
                        base["times"] = norm
                if saved.get("lang") in {"zh", "en"}:
                    base["lang"] = saved["lang"]
                if "dedup" in saved:
                    base["dedup"] = bool(saved["dedup"])
                for key in ("app_id", "app_secret", "webhook_url", "webhook_secret", "receive_id"):
                    if key in saved and saved[key] is not None:
                        base[key] = str(saved[key]).strip()
                if saved.get("receive_id_type") in {"chat_id", "open_id", "user_id"}:
                    base["receive_id_type"] = saved["receive_id_type"]
        except Exception:
            pass
    return base


def save_feishu_settings(updates: dict) -> dict:
    """保存飞书配置到 data/feishu_settings.json（密钥字段留空时保留原值，传入 clear_* 时清空）。"""
    cur = get_feishu_settings()
    if "enabled" in updates and updates["enabled"] is not None:
        cur["enabled"] = bool(updates["enabled"])
    if "times" in updates and updates["times"] is not None:
        norm = _normalize_times(updates["times"])
        if not norm:
            raise ValueError("invalid_times")
        cur["times"] = norm
    if "lang" in updates and updates["lang"] in {"zh", "en"}:
        cur["lang"] = updates["lang"]
    if "dedup" in updates and updates["dedup"] is not None:
        cur["dedup"] = bool(updates["dedup"])
    if "app_id" in updates and updates["app_id"] is not None:
        cur["app_id"] = str(updates["app_id"]).strip()
    if "receive_id" in updates and updates["receive_id"] is not None:
        cur["receive_id"] = str(updates["receive_id"]).strip()
    if "receive_id_type" in updates and updates["receive_id_type"] in {"chat_id", "open_id", "user_id"}:
        cur["receive_id_type"] = updates["receive_id_type"]

    for secret_key in ("app_secret", "webhook_url", "webhook_secret"):
        if updates.get(f"clear_{secret_key}"):
            cur[secret_key] = ""
        elif secret_key in updates and updates[secret_key] is not None:
            val = str(updates[secret_key]).strip()
            if val:
                cur[secret_key] = val

    FEISHU_SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    FEISHU_SETTINGS_PATH.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(FEISHU_SETTINGS_PATH, 0o600)
    except OSError:
        pass
    return cur


def public_feishu_settings() -> dict:
    """返回前端展示用的脱敏配置视图，绝不直接下发明文密钥。"""
    s = get_feishu_settings()
    configured = bool(s["app_id"] and s["app_secret"] and (s["webhook_url"] or s["receive_id"]))
    return {
        "enabled": s["enabled"],
        "times": ",".join(s["times"]),
        "schedule_info": describe_schedule_slots(s["times"]),
        "auto_update_info": describe_schedule_slots(AUTO_UPDATE_TIMES),
        "lang": s["lang"],
        "dedup": s["dedup"],
        "app_id": s["app_id"],
        "has_app_secret": bool(s["app_secret"]),
        "app_secret_masked": _mask_secret(s["app_secret"], 3, 4),
        "has_webhook_url": bool(s["webhook_url"]),
        "webhook_url_masked": _mask_secret(s["webhook_url"], 24, 6),
        "has_webhook_secret": bool(s["webhook_secret"]),
        "receive_id": s["receive_id"],
        "receive_id_type": s["receive_id_type"],
        "configured": configured,
    }


def paddle_configured() -> bool:
    return bool(PADDLE_API_KEY and PADDLE_VENDOR_ID and PADDLE_PRICE_ID_CNY)


def resend_configured() -> bool:
    return bool(RESEND_API_KEY and RESEND_FROM_EMAIL)


def feishu_configured() -> bool:
    s = get_feishu_settings()
    return bool(s["app_id"] and s["app_secret"] and (s["webhook_url"] or s["receive_id"]))
