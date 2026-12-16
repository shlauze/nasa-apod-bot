"""One lazy async MongoDB client per bot process."""
import logging
import os

logger = logging.getLogger(__name__)
_client = None


def get_db():
    global _client
    uri = os.getenv("MONGODB_URI")
    if not uri:
        return None
    name = os.getenv("MONGODB_DATABASE")
    if not name:
        raise ValueError("MONGODB_DATABASE must be configured")
    if _client is None:
        from pymongo import AsyncMongoClient
        _client = AsyncMongoClient(
            uri, maxPoolSize=3, minPoolSize=0,
            serverSelectionTimeoutMS=3000, timeoutMS=5000,
            tz_aware=True,
        )
    return _client[name]


async def initialize_database():
    db = get_db()
    if db is None:
        return
    await db.command("ping")
    await db.users.create_index("last_seen")
    await db.events.create_index([("event", 1), ("timestamp", -1)])
    # Preserve the same TTL definition as the manual migration.
    await db.events.create_index("timestamp", expireAfterSeconds=90 * 86400)
    await db.events.create_index([("user_id", 1), ("timestamp", -1)])


async def close_database():
    global _client
    if _client is not None:
        await _client.close()
        _client = None
