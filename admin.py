"""Private, allowlisted commands; no analytics endpoints exposed over HTTP."""
import csv
import io
from datetime import datetime, timedelta, timezone

from aiogram.filters import Command
from aiogram.types import BufferedInputFile

from analytics import admin_ids, get_stats
from database import get_db
from storage import delete_user_data

PAGE_SIZE = 10


def format_time(value):
    return value.strftime("%Y-%m-%d %H:%M UTC") if value else "—"


def safe_csv(value):
    text = str(value if value is not None else "")
    # Protect spreadsheet users from formula injection in Telegram profile fields.
    if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(("\t", "\r", "\n")):
        return "'" + text
    return text


async def admin_handler(message, command):
    if message.chat.type != "private" or not message.from_user or message.from_user.id not in admin_ids():
        return
    name = command.command
    if name == "admin":
        await message.answer(
            "NASA APOD · Admin\n/stats — статистика\n/users [страница] — пользователи\n"
            "/active [страница] — активные за 7 дней\n/analytics — события за 7 дней\n"
            "/export [страница] — CSV (до 1000 записей)\n/health — состояние базы",
            parse_mode=None,
        )
        return
    try:
        db = get_db()
        if db is None:
            await message.answer("MongoDB не настроена.")
            return
        if name == "health":
            await db.command("ping")
            await message.answer("MongoDB: OK")
        elif name == "stats":
            s = await get_stats(db)
            await message.answer(
                f"NASA APOD · Статистика\nВсего: {s['total']}\n"
                f"Активные 24ч / 7д / 30д: {s['active_1']} / {s['active_7']} / {s['active_30']}\n"
                f"Новые за 7 дней: {s['new_7']}\nRU: {s['ru']} · EN: {s['en']}\n"
                f"Запросы APOD за 24ч: {s['requests']}\nОшибки получения APOD: {s['errors']}",
                parse_mode=None,
            )
        elif name in ("users", "active", "export"):
            arg = (command.args or "1").strip()
            if not arg.isascii() or not arg.isdigit() or len(arg) > 6 or int(arg) < 1:
                await message.answer("Укажи номер страницы, например /users 2.")
                return
            page = int(arg)
            limit = 1000 if name == "export" else PAGE_SIZE
            query = {"last_seen": {"$gte": datetime.now(timezone.utc) - timedelta(days=7)}} if name == "active" else {}
            cursor = db.users.find(query).sort([("last_seen", -1), ("_id", 1)]).skip((page - 1) * limit).limit(limit)
            users = await cursor.to_list(length=limit)
            if not users:
                await message.answer("На этой странице нет пользователей.")
                return
            if name == "export":
                buf = io.StringIO()
                writer = csv.writer(buf)
                fields = ["_id", "first_name", "last_name", "username", "language",
                          "first_seen", "last_seen", "total_requests", "referral_source"]
                writer.writerow(fields)
                for user in users:
                    writer.writerow([safe_csv(user.get(k)) for k in fields])
                await message.answer_document(BufferedInputFile(
                    buf.getvalue().encode("utf-8-sig"), filename=f"users-page-{page}.csv"))
                return
            total = await db.users.count_documents(query)
            lines = [f"Пользователи · {page}/{(total + limit - 1) // limit}"]
            for user in users:
                display = " ".join(str(user.get(k) or "")[:64] for k in ("first_name", "last_name")).strip() or "Имя пока неизвестно"
                username = " @" + str(user["username"])[:64] if user.get("username") else ""
                lines.append(f"{display}{username}\nID: {user['_id']} · {user.get('language', '—')} · APOD: {user.get('total_requests', 0)}\nАктивность: {format_time(user.get('last_seen'))}")
            await message.answer("\n\n".join(lines), parse_mode=None)
        elif name == "analytics":
            pipeline = [
                {"$match": {"timestamp": {"$gte": datetime.now(timezone.utc) - timedelta(days=7)}}},
                {"$group": {"_id": "$event", "count": {"$sum": 1}}},
                {"$sort": {"count": -1}}, {"$limit": 20},
            ]
            events = await (await db.events.aggregate(pipeline)).to_list(length=20)
            await message.answer("События за 7 дней:\n" + ("\n".join(
                f"{row['_id']}: {row['count']}" for row in events) or "Пока нет событий"),
                parse_mode=None)
    except Exception:
        await message.answer("База временно недоступна. Попробуй позже.")


PRIVACY = {
    "ru": "Бот сохраняет Telegram ID, имя профиля, username, настройки языка и события использования для статистики. Тексты сообщений и даты рождения в аналитике не сохраняются. События хранятся 90 дней. /delete_my_data — удалить данные; следующее использование создаст новую запись.",
    "en": "The bot stores Telegram ID, profile name, username, language preferences and usage events for analytics. Message text and birth dates are not stored in analytics. Events are retained for 90 days. /delete_my_data deletes your data; using the bot again creates a new record.",
}


async def privacy_handler(message):
    if message.chat.type != "private" or not message.from_user:
        return
    # Do not create a record merely for reading the notice.
    lang = "en" if (message.from_user.language_code or "").startswith("en") else "ru"
    await message.answer(PRIVACY[lang], parse_mode=None)


async def delete_handler(message):
    if message.chat.type != "private" or not message.from_user:
        return
    try:
        await delete_user_data(message.from_user.id)
        await message.answer("Данные удалены / Your data was deleted.")
    except Exception:
        await message.answer("Не удалось удалить данные. Попробуйте позже. / Deletion failed. Try again later.")


def register_admin(dp):
    dp.message.register(admin_handler, Command("admin", "stats", "users", "active", "analytics", "export", "health"))
    dp.message.register(privacy_handler, Command("privacy"))
    dp.message.register(delete_handler, Command("delete_my_data"))
