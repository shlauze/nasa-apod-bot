import asyncio
import unittest
from datetime import date
from unittest.mock import AsyncMock, patch

from aiohttp import web

import nasa
from bot import parse_user_date, send_apod


DAY = date(2006, 8, 26)
ARTICLE = "https://science.nasa.gov/image-article/apod-2006-august-26-apollo-17/"
PHOTO = "https://assets.science.nasa.gov/apod/apollo17.jpg?w=2015&h=2172"


def payload(**overrides):
    data = {
        "date": DAY.isoformat(),
        "title": "Apollo 17: VIP Site Anaglyph",
        "explanation": '<strong>Explanation:</strong> See <a href="https://example.com">the Moon</a> &amp; rover.<br><br>Second paragraph.',
        "media_type": "image",
        "url": ARTICLE,
        "permalink": ARTICLE,
        "hdurl": PHOTO,
    }
    data.update(overrides)
    return data


class ApodDataTests(unittest.TestCase):
    def test_image_and_article_are_separate(self):
        data = nasa.normalize_apod(payload(), DAY)
        self.assertEqual(data["url"], PHOTO)
        self.assertEqual(data["page_url"], ARTICLE)
        self.assertEqual(data["explanation"], "See the Moon & rover.\n\nSecond paragraph.")

    def test_rejects_logo_wrong_date_and_missing_media(self):
        for change in (
            {"title": "NASA Science"},
            {"hdurl": "https://science.nasa.gov/nasa-logo@2x.png"},
            {"date": "2006-08-27"},
            {"hdurl": None},
            {"explanation": ""},
            {"permalink": "javascript:alert(1)"},
        ):
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                nasa.normalize_apod(payload(**change), DAY)

    def test_video_opens_article_and_does_not_send_poster(self):
        for kind in ("video", "iframe"):
            data = nasa.normalize_apod(payload(media_type=kind), DAY)
            self.assertEqual(data["media_type"], "video")
            self.assertEqual(data["url"], ARTICLE)
            self.assertIsNone(data["hdurl"])

    def test_html_entities_and_hidden_content(self):
        self.assertEqual(nasa._plain_text('<p>A &lt; B</p><script>bad()</script><p>C</p>'), "A < B\n\nC")

    def test_dates_from_screenshot(self):
        for value in ("26.08,2006", "26.08.2006", "2006-08-26"):
            self.assertEqual(parse_user_date(value), DAY)
        self.assertIsNone(parse_user_date("31.02,2006"))


class ApodRequestTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.status = 200
        self.data = payload()
        self.raw_body = None
        self.requests = []

        async def handler(request):
            self.requests.append(request.path)
            if self.raw_body is not None:
                return web.Response(text=self.raw_body, content_type="text/html")
            return web.json_response(self.data, status=self.status)

        app = web.Application()
        app.router.add_get('/{day}', handler)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, '127.0.0.1', 0)
        await site.start()
        port = self.runner.addresses[0][1]
        self.url_patch = patch.object(nasa, 'NASA_URL', f'http://127.0.0.1:{port}')
        self.url_patch.start()

    async def asyncTearDown(self):
        self.url_patch.stop()
        await self.runner.cleanup()

    async def test_public_endpoint_date_and_image(self):
        data = await nasa.get_apod(DAY)
        self.assertEqual(self.requests, ['/060826'])
        self.assertEqual(data['url'], PHOTO)

    async def test_not_found_is_distinct_from_service_errors(self):
        for status, error in ((404, ValueError), (429, RuntimeError), (503, RuntimeError)):
            self.status = status
            with self.subTest(status=status), self.assertRaises(error):
                await nasa.get_apod(DAY)

    async def test_html_response_is_not_an_apod(self):
        self.raw_body = '<html>NASA Science</html>'
        with self.assertRaises(RuntimeError):
            await nasa.get_apod(DAY)

    async def test_timeout_is_reported_without_raw_network_details(self):
        with patch.object(nasa.aiohttp.ClientSession, 'get', side_effect=asyncio.TimeoutError):
            with self.assertRaisesRegex(RuntimeError, 'NASA'):
                await nasa.get_apod(DAY)


class BotDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_photo_uses_media_and_button_uses_article(self):
        message = AsyncMock()
        with patch('bot.get_user_language', return_value='en'), patch(
            'bot.get_apod', new=AsyncMock(return_value=nasa.normalize_apod(payload(), DAY))
        ):
            await send_apod(message, DAY, user_id=123)
        sent = message.answer_photo.call_args.kwargs
        self.assertEqual(sent['photo'], PHOTO)
        links = [b.url for row in sent['reply_markup'].inline_keyboard for b in row if b.url]
        self.assertIn(ARTICLE, links)
        self.assertIn('the Moon &amp; rover.', sent['caption'])
        self.assertNotIn('&lt;strong&gt;', sent['caption'])


if __name__ == '__main__':
    unittest.main()
