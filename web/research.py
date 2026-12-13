"""Bounded public-page research that reports snippets and fetch failures honestly."""

from __future__ import annotations

import ipaddress
import http.client
import re
import socket
import ssl
import time
import urllib.parse
from html.parser import HTMLParser
from urllib.robotparser import RobotFileParser

from web.search import DuckDuckGoSearch


class _TextParser(HTMLParser):
    SKIP_TAGS = {"script", "style", "noscript", "svg"}

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.skip_depth = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in self.SKIP_TAGS:
            self.skip_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP_TAGS and self.skip_depth:
            self.skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if not self.skip_depth:
            text = " ".join(data.split())
            if text:
                self.parts.append(text)


class Researcher:
    def __init__(self, search=None, timeout: float = 8):
        self.search_backend = search or DuckDuckGoSearch(timeout=timeout)
        self.timeout = min(max(timeout, 1), 20)
        self._robots: dict[str, RobotFileParser | None] = {}
        self._last_request: dict[str, float] = {}

    @staticmethod
    def _validated_endpoint(url: str):
        parsed = urllib.parse.urlparse(url)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.fragment
        ):
            raise ValueError("Only public HTTP(S) source URLs are allowed.")
        host = parsed.hostname.lower()
        if host in ("localhost",) or host.endswith((".localhost", ".local", ".internal")):
            raise ValueError("Private and local source hosts are not allowed.")
        try:
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            if not 1 <= port <= 65535:
                raise ValueError("Source URL port is invalid.")
            addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except (OSError, ValueError) as exc:
            raise ValueError("Source host could not be resolved.") from exc
        if not addresses:
            raise ValueError("Private and local source hosts are not allowed.")
        for item in addresses:
            try:
                address = ipaddress.ip_address(item[4][0])
            except ValueError as exc:
                raise ValueError("Source host resolved to an invalid address.") from exc
            if (
                not address.is_global
                or address.is_loopback
                or address.is_private
                or address.is_link_local
                or address.is_reserved
                or address.is_multicast
                or address.is_unspecified
            ):
                raise ValueError("Private and local source hosts are not allowed.")
        return parsed, host, port, addresses[0]

    @staticmethod
    def _public_url(url: str) -> tuple[str, str]:
        parsed, host, _port, _address = Researcher._validated_endpoint(url)
        return parsed.geturl(), host

    def _request(self, url: str, endpoint=None) -> tuple[str, str]:
        parsed, host, port, address = endpoint or self._validated_endpoint(url)
        if parsed.scheme == "https":
            connection = _PinnedHTTPSConnection(host, port, address, self.timeout)
        else:
            connection = _PinnedHTTPConnection(host, port, address, self.timeout)
        path = urllib.parse.urlunsplit(("", "", parsed.path or "/", parsed.query, ""))
        try:
            connection.request(
                "GET",
                path,
                headers={
                    "Host": parsed.netloc,
                    "User-Agent": "HUNT-AI/4.0 (personal research)",
                    "Connection": "close",
                },
            )
            response = connection.getresponse()
            if 300 <= response.status < 400:
                raise ValueError("Page redirects; it was not fetched.")
            if response.status >= 400:
                raise ValueError(f"Page returned HTTP {response.status}; it was not read.")
            content_type = response.getheader("Content-Type", "")
            if "text/html" not in content_type and "text/plain" not in content_type:
                raise ValueError("Page is not HTML or text; it was not read.")
            raw = response.read(512 * 1024).decode("utf-8", errors="replace")
            return raw, content_type
        except (OSError, http.client.HTTPException, ssl.SSLError) as exc:
            raise ValueError("Page could not be reached; it was not read.") from exc
        finally:
            connection.close()

    def _allowed_by_robots(self, url: str, host: str) -> bool:
        parsed = urllib.parse.urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin not in self._robots:
            parsed = urllib.parse.urlparse(url)
            robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
            parser = RobotFileParser(robots_url)
            try:
                content, _content_type = self._request(robots_url)
                parser.parse(content.splitlines())
                self._robots[origin] = parser
            except (ValueError, OSError, TimeoutError):
                # If robots.txt cannot be checked, do not fetch that page.
                self._robots[origin] = None
        robots = self._robots[origin]
        return bool(robots and robots.can_fetch("HUNT-AI/4.0", url))

    def _fetch(self, url: str) -> str:
        endpoint = self._validated_endpoint(url)
        parsed, host, _port, _address = endpoint
        url = parsed.geturl()
        if not self._allowed_by_robots(url, host):
            raise ValueError("Page was not fetched (robots policy unavailable or disallows access).")
        origin = f"{parsed.scheme}://{parsed.netloc}"
        delay = 1.0 - (time.monotonic() - self._last_request.get(origin, 0))
        if delay > 0:
            time.sleep(delay)
        try:
            raw, _content_type = self._request(url, endpoint)
        finally:
            self._last_request[origin] = time.monotonic()
        parser = _TextParser()
        parser.feed(raw)
        return " ".join(parser.parts)[:6000]

    def research(self, query: str, max_sources: int = 5) -> dict:
        max_sources = min(max(int(max_sources), 1), 20)
        found = self.search_backend.search(query, limit=max_sources)
        sources = []
        for result in found[:max_sources]:
            source = {"title": result["title"], "url": result["url"], "snippet": result["snippet"]}
            try:
                source["content"] = self._fetch(result["url"])
                source["status"] = "read"
            except (ValueError, OSError) as exc:
                source["status"] = "snippet_only" if source["snippet"] else "unavailable"
                source["note"] = str(exc)
            sources.append(source)
        findings = []
        for index, source in enumerate(sources, start=1):
            evidence = source.get("content") or source.get("snippet")
            if not evidence:
                continue
            sentences = [
                part.strip() for part in re.split(r"(?<=[.!?])\s+", evidence) if part.strip()
            ]
            findings.append({
                "source": index,
                "excerpt": " ".join(sentences[:2])[:500],
                "url": source["url"],
                "status": source["status"],
                "evidence_type": "page_text" if source["status"] == "read" else "search_snippet",
                "certainty": "source claim; not independently verified",
            })
        return {
            "query": query,
            "sources_returned": len(sources),
            "sources_read": sum(source["status"] == "read" for source in sources),
            "sources": sources,
            "findings": findings,
            "summary": " ".join(
                f"[{finding['source']}] {finding['excerpt']}" for finding in findings
            ) or "No source text was accessible to summarize.",
            "caveat": (
                "This is an extractive summary of accessible page text or search snippets, not a "
                "verified consensus. Treat unsupported or conflicting claims as uncertain."
            ),
        }


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host: str, port: int, address, timeout: float):
        super().__init__(host, port, timeout=timeout)
        self._address = address

    def connect(self) -> None:
        family, socktype, proto, _canonname, sockaddr = self._address
        sock = socket.socket(family, socktype, proto)
        sock.settimeout(self.timeout)
        try:
            sock.connect(sockaddr)
        except OSError:
            sock.close()
            raise
        self.sock = sock


class _PinnedHTTPSConnection(_PinnedHTTPConnection):
    def __init__(self, host: str, port: int, address, timeout: float):
        super().__init__(host, port, address, timeout)
        self._context = ssl.create_default_context()

    def connect(self) -> None:
        super().connect()
        try:
            self.sock = self._context.wrap_socket(self.sock, server_hostname=self.host)
        except ssl.SSLError:
            self.close()
            raise

