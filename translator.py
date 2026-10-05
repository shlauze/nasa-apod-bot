import asyncio
import html
import logging
import time
from collections import OrderedDict
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import aiohttp

logger = logging.getLogger(__name__)
GOOGLE_URL = "https://translate.googleapis.com/translate_a/single"
CACHE_SIZE = 512
RETRY_DELAY = 1.0
_translation_cache: OrderedDict[tuple[str, str], str] = OrderedDict()
_request_lock = asyncio.Lock()
_retry_after = 0.0
_HEADERS = {"User-Agent": "NASA-APOD-Bot", "Accept": "application/json"}


class TranslationUnavailable(RuntimeError):
    """The caller may show the original, but must label it as untranslated."""


def _cooldown_seconds(value: str | None) -> float:
    try:
        return max(60.0, float(value))
    except (TypeError, ValueError):
        try:
            until = parsedate_to_datetime(value)
            return max(60.0, (until - datetime.now(timezone.utc)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return 60.0


async def _translate_google_api(text: str, target_lang: str) -> str:
    global _retry_after
    params = {"client": "gtx", "sl": "en", "tl": target_lang, "dt": "t", "q": text}
    timeout = aiohttp.ClientTimeout(total=10)
    async with aiohttp.ClientSession(headers=_HEADERS, timeout=timeout) as session:
        for attempt in range(2):
            try:
                # Use the same form request for titles and descriptions.
                async with session.post(GOOGLE_URL, data=params) as resp:
                    if resp.status == 429:
                        _retry_after = time.monotonic() + _cooldown_seconds(resp.headers.get("Retry-After"))
                        raise TranslationUnavailable("Google rate limit (HTTP 429)")
                    if resp.status >= 500 and attempt == 0:
                        await asyncio.sleep(RETRY_DELAY)
                        continue
                    if resp.status != 200:
                        raise TranslationUnavailable(f"Google HTTP {resp.status}")
                    data = await resp.json()
            except (aiohttp.ClientConnectionError, aiohttp.ServerTimeoutError, asyncio.TimeoutError) as exc:
                if attempt == 0:
                    await asyncio.sleep(RETRY_DELAY)
                    continue
                raise TranslationUnavailable("Google connection timed out or failed") from exc
            except (aiohttp.ClientError, ValueError) as exc:
                raise TranslationUnavailable("Invalid response from Google") from exc

            if not isinstance(data, list) or not data or not isinstance(data[0], list) or not data[0]:
                raise TranslationUnavailable("Missing translation in Google response")
            chunks = []
            for chunk in data[0]:
                if not isinstance(chunk, list) or not chunk or not isinstance(chunk[0], str):
                    raise TranslationUnavailable("Incomplete translation in Google response")
                chunks.append(chunk[0])
            translated = html.unescape("".join(chunks)).strip()
            if not translated:
                raise TranslationUnavailable("Empty translation from Google")
            return translated
    raise TranslationUnavailable("Google translation failed")


async def translate_text(text: str, target_lang: str = "ru") -> str:
    """Cache successful translations; report failures instead of hiding them."""
    if not text or not text.strip() or target_lang == "en":
        return text
    key = (text.strip(), target_lang)
    # Serialize requests and recheck the cache so simultaneous users share results.
    async with _request_lock:
        if key in _translation_cache:
            _translation_cache.move_to_end(key)
            return _translation_cache[key]
        if time.monotonic() < _retry_after:
            raise TranslationUnavailable("Waiting after Google's rate limit")
        try:
            translated = await _translate_google_api(*key)
        except TranslationUnavailable as exc:
            logger.warning("Translation to %s unavailable: %s", target_lang, exc)
            raise
        _translation_cache[key] = translated
        if len(_translation_cache) > CACHE_SIZE:
            _translation_cache.popitem(last=False)
        return translated
