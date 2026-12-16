import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import analytics
import storage


class AnalyticsTests(unittest.IsolatedAsyncioTestCase):
    def test_whitelist(self):
        self.assertEqual(analytics.classify_message("/start threads"), ("command:start", "threads"))
        self.assertEqual(analytics.classify_message("/start secret-value"), ("command:start", None))
        self.assertEqual(analytics.classify_message("01.01.2000"), ("input", None))
        self.assertEqual(analytics.classify_message("/stats"), (None, None))
        self.assertEqual(analytics.classify_callback("date:2000-01-01"), "date_selected")
        self.assertEqual(analytics.classify_callback("menu:unknown"), "other_callback")

    def test_admin_ids(self):
        with patch.dict(os.environ, {"ADMIN_IDS": "123,456,not-a-number"}):
            self.assertEqual(analytics.admin_ids(), {123, 456})
        with patch.dict(os.environ, {"ADMIN_IDS": ""}):
            self.assertEqual(analytics.admin_ids(), set())

    async def test_interaction_preserves_existing_language(self):
        db = SimpleNamespace(users=SimpleNamespace(update_one=AsyncMock()),
                             events=SimpleNamespace(insert_one=AsyncMock()))
        user = SimpleNamespace(id=123, first_name="Example", last_name=None,
                               username=None, language_code="en", is_bot=False)
        with patch.object(analytics, "get_db", return_value=db), patch.object(analytics, "enabled", return_value=True):
            await analytics.track_interaction(user, "command:start", "threads")
        update = db.users.update_one.call_args_list[0].args[1]
        self.assertNotIn("language", update["$set"])
        self.assertEqual(update["$setOnInsert"]["language"], "en")
        event = db.events.insert_one.call_args.args[0]
        self.assertEqual(set(event), {"user_id", "event", "timestamp"})

    async def test_analytics_failure_does_not_raise(self):
        db = SimpleNamespace(users=SimpleNamespace(update_one=AsyncMock(side_effect=RuntimeError("offline"))))
        user = SimpleNamespace(id=123, first_name="Example", last_name=None,
                               username=None, language_code="en", is_bot=False)
        with patch.object(analytics, "get_db", return_value=db), patch.object(analytics, "enabled", return_value=True):
            await analytics.track_interaction(user, "input")

    async def test_mongodb_language_existing(self):
        db = SimpleNamespace(users=SimpleNamespace(find_one=AsyncMock(return_value={"language": "ru"})))
        with patch.object(storage, "get_db", return_value=db):
            self.assertEqual(await storage.get_user_language(123, "en"), "ru")

    async def test_mongodb_language_change_and_delete(self):
        db = SimpleNamespace(users=SimpleNamespace(update_one=AsyncMock(), delete_one=AsyncMock()),
                             events=SimpleNamespace(delete_many=AsyncMock()))
        with patch.object(storage, "get_db", return_value=db), patch.object(storage, "_load_settings", return_value={}):
            self.assertTrue(await storage.set_user_language(123, "en"))
            self.assertFalse(await storage.set_user_language(123, "bad"))
            await storage.delete_user_data(123)
        db.users.update_one.assert_awaited_once()
        db.users.delete_one.assert_awaited_once_with({"_id": 123})
        db.events.delete_many.assert_awaited_once_with({"user_id": 123})

    async def test_local_fallback(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(storage, "get_db", return_value=None), patch.object(storage, "_memory_cache", {}), patch.object(storage, "SETTINGS_FILE", str(Path(tmp)/"settings.json")):
            self.assertEqual(await storage.get_user_language(123, "en"), "en")
            self.assertTrue(await storage.set_user_language(123, "ru"))
            self.assertEqual(await storage.get_user_language(123, "en"), "ru")


if __name__ == "__main__":
    unittest.main()
