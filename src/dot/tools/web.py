import asyncio
import ipaddress
import json
import socket
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from urllib.parse import urlencode, urlsplit

import httpx

from dot.security.permissions import Blocked

_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_WIKI_UA = "DOTDesktop/1.0 (https://localhost)"


def public_url(raw: str) -> httpx.URL:
    try:
        url = httpx.URL(raw)
    except httpx.InvalidURL as exc:
        raise Blocked("Invalid URL.") from exc
    if (
        url.scheme != "https"
        or not url.host
        or url.userinfo
        or url.port not in (None, 443)
    ):
        raise Blocked("Use a public HTTPS URL without credentials.")
    if urlsplit(raw).fragment or any(ord(c) < 32 for c in raw):
        raise Blocked("Invalid URL.")
    return url


class PageText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.hidden = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "template"}:
            self.hidden += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "template"}:
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data: str) -> None:
        if not self.hidden and data.strip():
            self.parts.append(data.strip())


def _plain_text(html_fragment: str) -> str:
    parser = PageText()
    parser.feed(html_fragment)
    return " ".join(parser.parts)


async def _fetch_body(
    raw: str,
    allowed_types: set[str],
    *,
    user_agent: str | None = None,
    max_bytes: int = 512000,
) -> tuple[str, str]:
    url = public_url(raw)
    headers = {
        "Host": url.raw_host.decode(),
        "Accept-Encoding": "identity",
    }
    if user_agent:
        headers["User-Agent"] = user_agent
    async with asyncio.timeout(15):
        hosts = await asyncio.get_running_loop().getaddrinfo(
            url.host, 443, type=socket.SOCK_STREAM
        )
        addresses = [ipaddress.ip_address(str(h[4][0])) for h in hosts]
        if not addresses or any(not a.is_global or a.is_multicast for a in addresses):
            raise Blocked("Private and reserved addresses are blocked.")
        async with (
            httpx.AsyncClient(trust_env=False, follow_redirects=False) as client,
            client.stream(
                "GET",
                url.copy_with(host=str(addresses[0])),
                headers=headers,
                extensions={"sni_hostname": url.raw_host.decode()},
            ) as r,
        ):
            r.raise_for_status()
            kind = r.headers.get("content-type", "").split(";")[0].strip().lower()
            if (
                kind not in allowed_types
                or r.headers.get("content-encoding", "identity").strip().lower()
                != "identity"
            ):
                raise Blocked("Unsupported response format.")
            data = bytearray()
            async for block in r.aiter_raw():
                if len(data) + len(block) > max_bytes:
                    raise Blocked("Page exceeds the size limit.")
                data.extend(block)
            return kind, data.decode(r.encoding or "utf-8", errors="replace")


async def fetch(raw: str) -> str:
    kind, text = await _fetch_body(raw, {"text/html", "text/plain"})
    if kind == "text/html":
        text = _plain_text(text)
    return text[:8000]


def _parse_rss_results(xml_text: str, limit: int = 5) -> list[dict[str, str]]:
    lowered = xml_text[:2048].casefold()
    if "<!doctype" in lowered or "<!entity" in lowered:
        raise Blocked("Unsafe XML payload.")
    root = ET.fromstring(xml_text)
    results: list[dict[str, str]] = []
    for item in root.findall(".//item"):
        title = _plain_text(item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub = (item.findtext("pubDate") or "").strip()
        snippet = _plain_text(item.findtext("description") or "").strip()
        if not title and not snippet:
            continue
        entry: dict[str, str] = {
            "source": "news",
            "title": title[:200],
        }
        if link and len(link) <= 140 and not link.startswith("https://news.google.com/rss/articles/"):
            entry["url"] = link
        if pub:
            entry["published"] = pub[:60]
        if snippet and not snippet.startswith(title.rsplit(" - ", 1)[0][:40]):
            entry["snippet"] = snippet[:240]
        results.append(entry)
        if len(results) >= limit:
            break
    return results


async def _search_wikipedia(query: str) -> list[dict[str, str]]:
    url = "https://en.wikipedia.org/w/api.php?" + urlencode(
        {
            "action": "query",
            "generator": "search",
            "gsrsearch": query,
            "gsrlimit": 3,
            "prop": "extracts|info",
            "inprop": "url",
            "exintro": 1,
            "explaintext": 1,
            "format": "json",
        }
    )
    _, body = await _fetch_body(
        url, {"application/json"}, user_agent=_WIKI_UA, max_bytes=512000
    )
    payload = json.loads(body)
    pages = sorted(
        payload.get("query", {}).get("pages", {}).values(),
        key=lambda p: p.get("index", 99),
    )
    results: list[dict[str, str]] = []
    for idx, page in enumerate(pages[:3]):
        extract = " ".join(str(page.get("extract", "")).split())
        title = str(page.get("title", "")).strip()
        page_url = str(page.get("fullurl", "")).strip()
        if not title or not extract:
            continue
        max_len = 2400 if idx == 0 else 900
        if len(extract) > max_len:
            head = max_len // 2 - 20
            tail = max_len - head - 5
            extract = extract[:head].rstrip() + " ... " + extract[-tail:].lstrip()
        results.append(
            {
                "source": "wikipedia",
                "title": title[:180],
                "url": page_url[:300],
                "snippet": extract,
            }
        )
    return results


async def _search_google_news(query: str) -> list[dict[str, str]]:
    url = "https://news.google.com/rss/search?" + urlencode(
        {"q": query, "hl": "en-IN", "gl": "IN", "ceid": "IN:en"}
    )
    xml_types = {"text/xml", "application/xml", "application/rss+xml", "text/plain"}
    _, body = await _fetch_body(
        url, xml_types, user_agent=_BROWSER_UA, max_bytes=1048576
    )
    return _parse_rss_results(body, limit=6)


async def search_web(query: str) -> str:
    """Run concurrent SSRF-guarded Wikipedia and news search and return JSON."""
    cleaned = query.strip()
    if not cleaned or len(cleaned) > 500 or any(ord(c) < 32 for c in cleaned):
        raise Blocked("Invalid search query.")
    wiki_res, news_res = await asyncio.gather(
        _search_wikipedia(cleaned),
        _search_google_news(cleaned),
        return_exceptions=True,
    )
    combined: list[dict[str, str]] = []
    if isinstance(wiki_res, list):
        combined.extend(wiki_res)
    if isinstance(news_res, list):
        combined.extend(news_res)
    return json.dumps({"query": cleaned, "results": combined}, ensure_ascii=False)
