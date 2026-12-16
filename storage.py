import json
import logging
import os
from datetime import datetime, timezone

from database import get_db

SETTINGS_FILE = "user_settings.json"
logger = logging.getLogger(__name__)

_memory_cache: dict[int, dict] = {}


def _load_settings() -> dict:
    global _memory_cache
    if _memory_cache:
        return _memory_cache

    if os.path.exists(SETTINGS_FILE):
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                # Convert string keys to int user_ids
                _memory_cache = {int(k): v for k, v in data.items()}
                return _memory_cache
        except Exception as e:
            logger.error("Failed to read %s: %s", SETTINGS_FILE, e)
            _memory_cache = {}
    return _memory_cache


def _save_settings():
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(_memory_cache, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("Failed to save %s: %s", SETTINGS_FILE, e)


def _get_local_language(user_id: int, telegram_lang: str | None = None) -> str:
    """Возвращает язык пользователя ('ru' или 'en')."""
    settings = _load_settings()
    if user_id in settings and "lang" in settings[user_id]:
        return settings[user_id]["lang"]

    # Автоопределение по telegram_lang
    if telegram_lang and telegram_lang.startswith("en"):
        default_lang = "en"
    else:
        default_lang = "ru"

    _set_local_language(user_id, default_lang)
    return default_lang


def _set_local_language(user_id: int, lang: str):
    """Сохраняет выбранный язык пользователя."""
    settings = _load_settings()
    if user_id not in settings:
        settings[user_id] = {}
    settings[user_id]["lang"] = lang
    _save_settings()

def default_language(telegram_lang=None):
    return "en" if (telegram_lang or "").startswith("en") else "ru"


async def get_user_language(user_id: int, telegram_lang: str | None = None) -> str:
    try:
        db = get_db()
        if db is None:
            return _get_local_language(user_id, telegram_lang)
        doc = await db.users.find_one({"_id": user_id}, {"language": 1})
        if doc and doc.get("language") in ("ru", "en"):
            return doc["language"]
        lang = default_language(telegram_lang)
        # Do not override a preference saved by another concurrent handler.
        await db.users.update_one(
            {"_id": user_id},
            {"$setOnInsert": {"language": lang,
                              "first_seen": datetime.now(timezone.utc),
                              "total_requests": 0}},
            upsert=True,
        )
        doc = await db.users.find_one({"_id": user_id}, {"language": 1})
        return (doc or {}).get("language") or lang
    except Exception:
        logger.warning("MongoDB language read failed")
        return default_language(telegram_lang)


async def set_user_language(user_id: int, lang: str) -> bool:
    if lang not in ("ru", "en"):
        return False
    try:
        db = get_db()
        if db is None:
            _set_local_language(user_id, lang)
            return True
        await db.users.update_one(
            {"_id": user_id},
            {"$set": {"language": lang},
             "$setOnInsert": {"first_seen": datetime.now(timezone.utc),
                              "total_requests": 0}},
            upsert=True,
        )
        return True
    except Exception:
        logger.warning("MongoDB language write failed")
        return False


async def delete_user_data(user_id: int):
    db = get_db()
    if db is not None:
        await db.events.delete_many({"user_id": user_id})
        await db.users.delete_one({"_id": user_id})
    settings = _load_settings()
    if user_id in settings:
        del settings[user_id]
        _save_settings()
