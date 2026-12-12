"""Replaceable DuckDuckGo HTML search backend with bounded parsing."""

from __future__ import annotations

import re
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from typing import Any


class _SearchParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.results: list[dict[str, str]] = []
        self._current: dict[str, str] | None = None
        self._capture = ""
        self._snippet_capture = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        classes = values.get("class", "") or ""
        if tag == "a" and "result__a" in classes:
            self._current = {"title": "", "url": values.get("href", "") or "", "snippet": ""}
            self._capture = "title"
        elif tag == "a" and "result-link" in classes:
            self._current = {"title": "", "url": values.get("href", "") or "", "snippet": ""}
            self._capture = "title"
        elif tag in ("a", "div", "td") and any(
            name in classes for name in ("result__snippet", "result-snippet")
        ):
            if self.results:
                self._current = self.results[-1]
                self._capture = "snippet"
                self._snippet_capture = True

    def handle_data(self, data: str) -> None:
        if self._current is not None and self._capture in ("title", "snippet"):
            self._current[self._capture] += data

    def handle_endtag(self, tag: str) -> None:
        if self._capture == "title" and tag == "a" and self._current is not None:
            if self._current["title"].strip() and self._current["url"]:
                title = re.sub(r"\s+", " ", self._current["title"]).strip()
                if title.casefold() not in ("more info", "more at"):
                    self.results.append(self._current)
            self._current = None
            self._capture = ""
        elif self._capture == "snippet" and tag in ("a", "div", "td"):
            self._capture = ""
            self._current = None
            self._snippet_capture = False


class DuckDuckGoSearch:
    def __init__(self, timeout: float = 8):
        self.timeout = min(max(timeout, 1), 20)

    def search(self, query: str, limit: int = 5) -> list[dict[str, str]]:
        if not isinstance(query, str) or not query.strip() or len(query) > 500:
            raise ValueError("Search query must be between 1 and 500 characters.")
        limit = min(max(int(limit), 1), 20)
        url = "https://lite.duckduckgo.com/lite/?" + urllib.parse.urlencode({"q": query})
        request = urllib.request.Request(url, headers={"User-Agent": "HUNT-AI/3.0 (personal research)"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                html = response.read(1024 * 1024).decode("utf-8", errors="replace")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise RuntimeError("Web search failed; check connectivity and try again.") from exc
        parser = _SearchParser()
        parser.feed(html)
        results = []
        for item in parser.results:
            target = item["url"].strip()
            if target.startswith("//"):
                target = "https:" + target
            parsed = urllib.parse.urlparse(target)
            redirected = urllib.parse.parse_qs(parsed.query).get("uddg")
            if redirected:
                target = redirected[0]
                parsed = urllib.parse.urlparse(target)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                continue
            target = urllib.parse.unquote(target)
            target_host = urllib.parse.urlparse(target).hostname or ""
            if target_host.lower() == "duckduckgo.com" or "/y.js" in urllib.parse.urlparse(target).path:
                continue
            results.append({
                "title": re.sub(r"\s+", " ", item["title"]).strip()[:300],
                "url": target[:2000],
                "snippet": re.sub(r"\s+", " ", item["snippet"]).strip()[:1000],
            })
            if len(results) >= limit:
                break
        return results

