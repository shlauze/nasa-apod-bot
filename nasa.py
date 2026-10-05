import asyncio
import re
from datetime import date
from html.parser import HTMLParser
from urllib.parse import urlsplit

# pyrefly: ignore [missing-import]
import aiohttp

# NASA moved APOD in September 2026. The legacy endpoint can now return
# a NASA logo with HTTP 200 instead of the requested picture.
NASA_URL = "https://science.nasa.gov/wp-json/wp/v2/apod-basic"
MIN_DATE = date(1995, 6, 16)


class _TextExtractor(HTMLParser):
    """Convert NASA HTML to text before translation and Telegram escaping."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden += 1
        elif tag in {"br", "p", "div", "li"} and not self.hidden:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.hidden = max(0, self.hidden - 1)
        elif tag in {"p", "div", "li"} and not self.hidden:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def _plain_text(value: str) -> str:
    parser = _TextExtractor()
    parser.feed(value)
    parser.close()
    text = re.sub(r"[^\S\n]+", " ", "".join(parser.parts))
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _http_url(value) -> bool:
    if not isinstance(value, str):
        return False
    try:
        parsed = urlsplit(value)
        return parsed.scheme in {"https", "http"} and bool(parsed.hostname)
    except ValueError:
        return False


def normalize_apod(data: dict, apod_date: date) -> dict:
    """Keep media/article URLs separate and reject unrelated NASA pages."""
    invalid = "NASA вернул некорректные данные APOD. Попробуйте позже."
    if not isinstance(data, dict) or data.get("date") != apod_date.isoformat():
        raise RuntimeError(invalid)
    if not all(isinstance(data.get(k), str) for k in ("title", "explanation")):
        raise RuntimeError(invalid)

    title = _plain_text(data["title"])
    explanation = re.sub(r"^Explanation:\s*", "", _plain_text(data["explanation"]), flags=re.I)
    page_url = data.get("permalink") or data.get("url")
    if not title or title.casefold() == "nasa science" or not explanation or not _http_url(page_url):
        raise RuntimeError(invalid)

    media_type = data.get("media_type")
    hd_url = data.get("hdurl")
    if media_type == "image":
        # `url` is now an HTML article; `hdurl` is the actual image.
        if not _http_url(hd_url) or "nasa-logo" in hd_url.lower():
            raise RuntimeError(invalid)
        media_url = hd_url
    elif media_type in {"video", "iframe"}:
        # Open the article containing the player, rather than sending its poster.
        media_type = "video"
        media_url = page_url
        hd_url = None
    else:
        raise RuntimeError(invalid)

    return {
        "date": apod_date.isoformat(),
        "title": title,
        "explanation": explanation,
        "media_type": media_type,
        "url": media_url,
        "hdurl": hd_url,
        "page_url": page_url,
    }


async def get_apod(apod_date: date) -> dict:
    # The new public endpoint uses YYMMDD and needs no NASA API key.
    url = f"{NASA_URL}/{apod_date:%y%m%d}"
    timeout = aiohttp.ClientTimeout(total=20)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url) as response:
                if response.status == 404:
                    raise ValueError("APOD для этой даты не найден.")
                if response.status == 429:
                    raise RuntimeError("NASA временно ограничил запросы. Попробуйте позже.")
                if response.status != 200:
                    raise RuntimeError(f"NASA API временно недоступен (HTTP {response.status}).")
                try:
                    data = await response.json()
                except (ValueError, aiohttp.ContentTypeError) as error:
                    raise RuntimeError("NASA вернул некорректный ответ. Попробуйте позже.") from error
    except (aiohttp.ClientError, asyncio.TimeoutError) as error:
        raise RuntimeError("Не удалось связаться с NASA. Попробуйте позже.") from error
    return normalize_apod(data, apod_date)
