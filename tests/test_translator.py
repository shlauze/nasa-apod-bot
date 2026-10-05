import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from unittest.mock import AsyncMock, patch

from aiohttp import web

import translator as tr
from bot import send_apod
from test_apod import DAY, payload
import nasa


class TranslationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tr._translation_cache.clear()
        tr._retry_after = 0
        tr._request_lock = asyncio.Lock()
        self.requests = []
        self.statuses = []
        self.headers = {}
        self.data = [[["Луна &amp; Земля", "Moon & Earth"]]]

        async def handler(request):
            self.requests.append((request.method, dict(await request.post())))
            status = self.statuses.pop(0) if self.statuses else 200
            return web.json_response(self.data, status=status, headers=self.headers)

        app = web.Application()
        app.router.add_route('*', '/translate', handler)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        await web.TCPSite(self.runner, '127.0.0.1', 0).start()
        url = f'http://127.0.0.1:{self.runner.addresses[0][1]}/translate'
        self.url_patch = patch.object(tr, 'GOOGLE_URL', url)
        self.url_patch.start()
        self.delay_patch = patch.object(tr, 'RETRY_DELAY', 0)
        self.delay_patch.start()

    async def asyncTearDown(self):
        self.url_patch.stop()
        self.delay_patch.stop()
        await self.runner.cleanup()
        tr._translation_cache.clear()
        tr._retry_after = 0

    async def test_short_and_long_text_use_post(self):
        for text in ('Moon & Earth', 'A long description. ' * 100):
            self.assertEqual(await tr.translate_text(text), 'Луна & Земля')
            method, body = self.requests[-1]
            self.assertEqual(method, 'POST')
            self.assertEqual(body['q'], text.strip())
            self.assertEqual(body['tl'], 'ru')

    async def test_concurrent_identical_requests_share_success(self):
        results = await asyncio.gather(*(tr.translate_text('Moon') for _ in range(6)))
        self.assertEqual(results, ['Луна & Земля'] * 6)
        self.assertEqual(len(self.requests), 1)

    async def test_english_and_empty_text_need_no_network(self):
        self.assertEqual(await tr.translate_text('Moon', 'en'), 'Moon')
        self.assertEqual(await tr.translate_text('  '), '  ')
        self.assertEqual(self.requests, [])

    async def test_rate_limit_stops_other_requests_but_keeps_cache_available(self):
        await tr.translate_text('Cached')
        self.statuses = [429]
        self.headers = {'Retry-After': '120'}
        with self.assertRaises(tr.TranslationUnavailable):
            await tr.translate_text('New')
        self.assertGreater(tr._retry_after - tr.time.monotonic(), 119)
        with self.assertRaises(tr.TranslationUnavailable):
            await tr.translate_text('Another')
        self.assertEqual(await tr.translate_text('Cached'), 'Луна & Земля')
        self.assertEqual(len(self.requests), 2)
        self.assertNotIn(('New', 'ru'), tr._translation_cache)
        tr._retry_after = 0
        self.assertEqual(await tr.translate_text('New'), 'Луна & Земля')

    async def test_service_error_retried_once(self):
        self.statuses = [503, 200]
        self.assertEqual(await tr.translate_text('Moon'), 'Луна & Земля')
        self.assertEqual(len(self.requests), 2)
        self.statuses = [503, 503]
        with self.assertRaises(tr.TranslationUnavailable):
            await tr.translate_text('Earth')
        self.assertEqual(len(self.requests), 4)

    async def test_timeout_retried_once_and_reported(self):
        with patch.object(tr.aiohttp.ClientSession, 'post', side_effect=asyncio.TimeoutError) as post:
            with self.assertRaises(tr.TranslationUnavailable):
                await tr.translate_text('Moon')
            self.assertEqual(post.call_count, 2)
        self.assertFalse(tr._translation_cache)

    async def test_malformed_response_not_cached_or_silently_returned(self):
        for data in (None, {}, [], [[]], [[[None]]], [[['OK'], None]], [[['  ']]]):
            self.data = data
            with self.subTest(data=data), self.assertRaises(tr.TranslationUnavailable):
                await tr.translate_text('Moon')
        self.assertFalse(tr._translation_cache)

    async def test_cache_evicts_old_entries(self):
        with patch.object(tr, 'CACHE_SIZE', 2):
            for text in ('one', 'two', 'one', 'three'):
                await tr.translate_text(text)
        self.assertEqual(list(tr._translation_cache), [('one', 'ru'), ('three', 'ru')])
        self.assertEqual(len(self.requests), 3)

    def test_retry_after_date_and_invalid_header(self):
        until = datetime.now(timezone.utc) + timedelta(minutes=5)
        self.assertGreater(tr._cooldown_seconds(format_datetime(until)), 290)
        for value in (None, 'invalid', '-1', '0'):
            self.assertEqual(tr._cooldown_seconds(value), 60)


class TranslatedDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_translation_success_and_partial_or_total_failure(self):
        for failures in (set(), {'title'}, {'description'}, {'title', 'description'}):
            async def translate(text, lang):
                field = 'title' if text.startswith('Apollo') else 'description'
                if field in failures:
                    raise tr.TranslationUnavailable('Test outage')
                return 'Луна & Земля' if field == 'title' else 'Описание Луны'

            message = AsyncMock()
            with patch('bot.get_user_language', return_value='ru'), patch(
                'bot.get_apod', new=AsyncMock(return_value=nasa.normalize_apod(payload(), DAY))
            ), patch('bot.translate_text', side_effect=translate):
                await send_apod(message, DAY, user_id=123)
            caption = message.answer_photo.call_args.kwargs['caption']
            self.assertEqual('Перевод временно недоступен' in caption, bool(failures))
            self.assertIn('Apollo' if 'title' in failures else 'Луна &amp; Земля', caption)
            self.assertIn('See the Moon' if 'description' in failures else 'Описание Луны', caption)


if __name__ == '__main__':
    unittest.main()
