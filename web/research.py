"""Bounded public-page research that reports snippets and fetch failures honestly."""

from __future__ import annotations

import ipaddress
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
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
    def _public_url(url: str) -> tuple[str, str]:
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("Only public HTTP(S) source URLs are allowed.")
        host = parsed.hostname.lower()
        if host in ("localhost",) or host.endswith((".localhost", ".local", ".internal")):
            raise ValueError("Private and local source hosts are not allowed.")
        try:
            addresses = {item[4][0] for item in socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))}
        except OSError as exc:
            raise ValueError("Source host could not be resolved.") from exc
        if not addresses or any(not ipaddress.ip_address(address).is_global for address in addresses):
            raise ValueError("Private and local source hosts are not allowed.")
        return parsed.geturl(), host

    def _allowed_by_robots(self, url: str, host: str) -> bool:
        if host not in self._robots:
            parsed = urllib.parse.urlparse(url)
            robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
            parser = RobotFileParser(robots_url)
            try:
                request = urllib.request.Request(
                    robots_url, headers={"User-Agent": "HUNT-AI/3.0 (personal research)"}
                )
                with urllib.request.build_opener(_NoRedirect).open(request, timeout=self.timeout) as response:
                    content = response.read(64 * 1024).decode("utf-8", errors="replace")
                parser.parse(content.splitlines())
                self._robots[host] = parser
            except (urllib.error.URLError, OSError, TimeoutError):
                # If robots.txt cannot be checked, do not fetch that page.
                self._robots[host] = None
        robots = self._robots[host]
        return bool(robots and robots.can_fetch("HUNT-AI/3.0", url))

    def _fetch(self, url: str) -> str:
        url, host = self._public_url(url)
        if not self._allowed_by_robots(url, host):
            raise ValueError("Page was not fetched (robots policy unavailable or disallows access).")
        delay = 1.0 - (time.monotonic() - self._last_request.get(host, 0))
        if delay > 0:
            time.sleep(delay)
        request = urllib.request.Request(url, headers={"User-Agent": "HUNT-AI/3.0 (personal research)"})
        opener = urllib.request.build_opener(_NoRedirect)
        try:
            with opener.open(request, timeout=self.timeout) as response:
                content_type = response.headers.get("Content-Type", "")
                if "text/html" not in content_type and "text/plain" not in content_type:
                    raise ValueError("Page is not HTML or text; it was not read.")
                raw = response.read(512 * 1024).decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            if 300 <= exc.code < 400:
                raise ValueError("Page redirects; it was not fetched.") from exc
            raise ValueError(f"Page returned HTTP {exc.code}; it was not read.") from exc
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise ValueError("Page could not be reached; it was not read.") from exc
        finally:
            self._last_request[host] = time.monotonic()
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


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

