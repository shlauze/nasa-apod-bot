"""Import an offline JSON backup without writing user data to GitHub."""
import asyncio
import json
import sys
from datetime import datetime, timezone

from dotenv import load_dotenv
from database import close_database, get_db
load_dotenv()


async def migrate(path):
    with open(path, encoding="utf-8") as fh:
        source = json.load(fh)
    # Validate the complete backup before making writes.
    records = [(int(uid), settings["lang"]) for uid, settings in source.items()]
    if any(uid <= 0 or lang not in ("ru", "en") for uid, lang in records):
        raise ValueError("Invalid user ID or language in backup")
    db = get_db()
    if db is None:
        raise RuntimeError("MongoDB is not configured")
    count = 0
    try:
        for uid, lang in records:
            result = await db.users.update_one(
                {"_id": uid},
                {"$setOnInsert": {
                    "language": lang, "first_seen": None, "last_seen": None,
                    "total_requests": 0, "migrated_at": datetime.now(timezone.utc),
                }},
                upsert=True,
            )
            count += int(result.upserted_id is not None)
        print(f"Imported {count} new records; total in MongoDB: {await db.users.count_documents({})}")
    finally:
        await close_database()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python migrate_users.py /path/to/user_settings_backup.json")
    asyncio.run(migrate(sys.argv[1]))
