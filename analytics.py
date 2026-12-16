"""Minimal, bounded analytics. Never store message text or requested dates."""
import logging
import os
from datetime import datetime, timedelta, timezone

from database import get_db
from storage import default_language

logger = logging.getLogger(__name__)
COMMANDS = frozenset(("start", "today", "random", "birthday", "date",
                      "language", "lang", "about", "cancel"))
ADMIN_COMMANDS = frozenset(("admin", "stats", "users", "active", "analytics",
                            "export", "health", "privacy", "delete_my_data"))
MENU_ACTIONS = frozenset(("home", "today", "random", "birthday",
                          "date", "language", "about"))
REFERRALS = frozenset(("instagram", "threads", "reddit", "tiktok",
                       "linkedin", "github", "youtube", "telegram"))


def enabled():
    return os.getenv("ANALYTICS_ENABLED", "true").lower() == "true"


def admin_ids():
    return {int(part.strip()) for part in os.getenv("ADMIN_IDS", "").split(",")
            if part.strip().isascii() and part.strip().isdigit()}


def classify_message(text):
    # Whitelist labels; never log arbitrary command arguments or message text.
    parts = (text or "").split(maxsplit=1)
    if not parts or not parts[0].startswith("/"):
        return "input", None
    command = parts[0][1:].split("@", 1)[0].lower()
    if command in ADMIN_COMMANDS:
        return None, None
    if command not in COMMANDS:
        return "other_command", None
    source = parts[1].strip().lower() if command == "start" and len(parts) == 2 else None
    return "command:" + command, source if source in REFERRALS else None


def classify_callback(data):
    prefix, _, action = (data or "").partition(":")
    if prefix == "menu" and action in MENU_ACTIONS:
        return "menu:" + action
    if prefix == "lang" and action in ("ru", "en"):
        return "language_changed"
    if prefix == "date":
        return "date_selected"
    return "other_callback"


async def track_interaction(user, event, source=None):
    if not enabled() or not event or user.is_bot:
        return
    try:
        db = get_db()
        if db is None:
            return
        now = datetime.now(timezone.utc)
        await db.users.update_one(
            {"_id": user.id},
            {"$set": {"first_name": user.first_name,
                      "last_name": user.last_name,
                      "username": user.username,
                      "telegram_language": user.language_code},
             "$max": {"last_seen": now},
             "$min": {"first_observed_at": now},
             "$setOnInsert": {"first_seen": now, "total_requests": 0,
                              "language": default_language(user.language_code)}},
            upsert=True,
        )
        if source:
            await db.users.update_one(
                {"_id": user.id, "referral_source": None},
                {"$set": {"referral_source": source}},
            )
        await db.events.insert_one({"user_id": user.id, "event": event,
                                    "timestamp": now})
    except Exception:
        logger.warning("Analytics interaction write failed")


async def track_apod(user_id, success, elapsed_ms):
    if not enabled() or not user_id:
        return
    try:
        db = get_db()
        if db is None:
            return
        await db.events.insert_one({
            "user_id": user_id, "event": "apod_request",
            "timestamp": datetime.now(timezone.utc),
            "success": success, "response_time_ms": elapsed_ms,
        })
        await db.users.update_one({"_id": user_id}, {"$inc": {"total_requests": 1}})
    except Exception:
        logger.warning("Analytics APOD write failed")


async def get_stats(db):
    now = datetime.now(timezone.utc)
    result = {"total": await db.users.count_documents({})}
    for days in (1, 7, 30):
        result[f"active_{days}"] = await db.users.count_documents(
            {"last_seen": {"$gte": now - timedelta(days=days)}})
    result["new_7"] = await db.users.count_documents(
        {"first_seen": {"$gte": now - timedelta(days=7)}})
    for lang in ("ru", "en"):
        result[lang] = await db.users.count_documents({"language": lang})
    query = {"event": "apod_request", "timestamp": {"$gte": now - timedelta(days=1)}}
    result["requests"] = await db.events.count_documents(query)
    result["errors"] = await db.events.count_documents({**query, "success": False})
    return result
