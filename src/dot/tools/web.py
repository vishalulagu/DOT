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
    raw: str, allowed_types: set[str], *, user_agent: str | None = None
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
                if len(data) + len(block) > 512000:
                    raise Blocked("Page exceeds the size limit.")
                data.extend(block)
            return kind, data.decode(r.encoding or "utf-8", errors="replace")


async def fetch(raw: str) -> str:
    kind, text = await _fetch_body(raw, {"text/html", "text/plain"})
    if kind == "text/html":
        text = _plain_text(text)
    return text[:8000]


def _parse_rss_results(xml_text: str, limit: int = 6) -> list[dict[str, str]]:
    lowered = xml_text[:2048].casefold()
    if "<!doctype" in lowered or "<!entity" in lowered:
        raise Blocked("Unsafe XML payload.")
    root = ET.fromstring(xml_text)
    results: list[dict[str, str]] = []
    for item in root.findall(".//item"):
        title = _plain_text(item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        snippet = _plain_text(item.findtext("description") or "").strip()
        if not title and not snippet:
            continue
        results.append(
            {
                "title": title[:180],
                "url": link[:400],
                "snippet": snippet[:320],
            }
        )
        if len(results) >= limit:
            break
    return results


async def search_web(query: str) -> str:
    """Run a bounded SSRF-guarded live web search and return structured results JSON."""
    cleaned = query.strip()
    if not cleaned or len(cleaned) > 500 or any(ord(c) < 32 for c in cleaned):
        raise Blocked("Invalid search query.")
    endpoints = [
        "https://www.bing.com/search?" + urlencode({"q": cleaned, "format": "rss"}),
        "https://news.google.com/rss/search?"
        + urlencode({"q": cleaned, "hl": "en-IN", "gl": "IN", "ceid": "IN:en"}),
    ]
    xml_types = {"text/xml", "application/xml", "application/rss+xml", "text/plain"}
    results: list[dict[str, str]] = []
    for endpoint in endpoints:
        try:
            _, body = await _fetch_body(endpoint, xml_types, user_agent=_BROWSER_UA)
            results = _parse_rss_results(body)
            if results:
                break
        except (httpx.HTTPError, ET.ParseError, TimeoutError):
            continue
    return json.dumps({"query": cleaned, "results": results}, ensure_ascii=False)
