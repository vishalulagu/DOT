import asyncio
import ipaddress
import socket
from html.parser import HTMLParser
from urllib.parse import urlsplit

import httpx

from dot.security.permissions import Blocked


def public_url(raw: str) -> httpx.URL:
    url = httpx.URL(raw)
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


async def fetch(raw: str) -> str:
    url = public_url(raw)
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
                headers={"Host": url.raw_host.decode(), "Accept-Encoding": "identity"},
                extensions={"sni_hostname": url.raw_host.decode()},
            ) as r,
        ):
            r.raise_for_status()
            kind = r.headers.get("content-type", "").split(";")[0].strip().lower()
            if (
                kind not in {"text/html", "text/plain"}
                or r.headers.get("content-encoding", "identity").strip().lower()
                != "identity"
            ):
                raise Blocked("Only uncompressed text pages are supported.")
            data = bytearray()
            async for block in r.aiter_raw():
                if len(data) + len(block) > 512000:
                    raise Blocked("Page exceeds the size limit.")
                data.extend(block)
            text = data.decode(r.encoding or "utf-8", errors="replace")
            if kind == "text/html":
                parser = PageText()
                parser.feed(text)
                text = " ".join(parser.parts)
            return text[:8000]
