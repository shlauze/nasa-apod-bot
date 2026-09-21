import html
import logging
# pyrefly: ignore [missing-import]
import aiohttp

logger = logging.getLogger(__name__)

# Память для кэширования: {(text, target_lang): translated_text}
_translation_cache: dict[tuple[str, str], str] = {}

# Заголовки для запроса
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
}


async def _translate_google_api(text: str, target_lang: str) -> str | None:
    """Переводит текст через публичный JSON API Google Translate (client=gtx)."""
    url = "https://translate.googleapis.com/translate_a/single"
    params = {
        "client": "gtx",
        "sl": "auto",
        "tl": target_lang,
        "dt": "t",
        "q": text,
    }
    timeout = aiohttp.ClientTimeout(total=10)
    async with aiohttp.ClientSession(headers=_HEADERS, timeout=timeout) as session:
        # Для длинных текстов используем POST, чтобы избежать превышения длины URL
        if len(text) > 500:
            async with session.post(url, data=params) as resp:
                if resp.status != 200:
                    logger.warning("Google Translate API POST returned status %s", resp.status)
                    return None
                data = await resp.json()
        else:
            async with session.get(url, params=params) as resp:
                if resp.status != 200:
                    logger.warning("Google Translate API GET returned status %s", resp.status)
                    return None
                data = await resp.json()

        if data and isinstance(data, list) and data[0]:
            translated_chunks = [chunk[0] for chunk in data[0] if chunk and chunk[0]]
            translated = "".join(translated_chunks)
            return html.unescape(translated).strip()
    return None


async def translate_text(text: str, target_lang: str = "ru") -> str:
    """
    Переводит текст на указанный язык (по умолчанию русский).
    Если целевой язык 'en' или текст пустой — возвращает исходный текст.
    Результаты сохраняются в кэш. При ошибке возвращает исходный текст.
    """
    if not text or not text.strip() or target_lang == "en":
        return text

    clean_text = text.strip()
    cache_key = (clean_text, target_lang)
    if cache_key in _translation_cache:
        return _translation_cache[cache_key]

    try:
        translated = await _translate_google_api(clean_text, target_lang)
        if translated:
            _translation_cache[cache_key] = translated
            return translated
    except Exception as e:
        logger.warning("Ошибка при переводе на '%s': %s", target_lang, e)

    # В случае сбоя возвращаем оригинальный текст
    return text

