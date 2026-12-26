from __future__ import annotations

import logging
from dataclasses import dataclass

import aiohttp
import feedparser

from app.categories import category_label, normalize_category_slug
from app.utils import format_datetime, strip_html, truncate_text

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class FeedEntry:
    item_key: str
    title: str
    link: str
    author: str
    summary_full: str
    summary_preview: str
    published_at: str
    source_text: str
    category_slug: str | None
    category_name: str


@dataclass(slots=True)
class FeedFetchResult:
    feed_title: str
    entries: list[FeedEntry]
    not_modified: bool = False


def parse_feed_bytes(
    raw: bytes,
    *,
    url: str,
    max_entries_per_feed: int,
    summary_preview_length: int = 180,
    tz_name: str = "Asia/Shanghai",
) -> FeedFetchResult:
    parsed = feedparser.parse(raw)
    feed_title = strip_html(parsed.feed.get("title")) or url

    raw_entries = (
        parsed.entries[:max_entries_per_feed]
        if max_entries_per_feed > 0
        else parsed.entries
    )

    entries: list[FeedEntry] = []
    for item in raw_entries:
        title = strip_html(item.get("title")) or "无标题"
        link = (item.get("link") or "").strip()
        raw_summary = item.get("summary") or item.get("description") or ""
        full_summary = strip_html(raw_summary)
        summary_preview = (
            truncate_text(full_summary, summary_preview_length)
            if summary_preview_length > 0
            else ""
        )

        author_detail = item.get("author_detail")
        author_raw = (
            item.get("author")
            or item.get("dc_creator")
            or (author_detail.get("name") if isinstance(author_detail, dict) else "")
            or ""
        )
        author = strip_html(author_raw)

        published_raw = (
            item.get("published")
            or item.get("updated")
            or item.get("created")
            or item.get("pubDate")
            or ""
        )
        item_key = (
            item.get("id")
            or item.get("guid")
            or link
            or f"{title}:{published_raw}"
        )

        tags = item.get("tags") or []
        tag_terms = [
            strip_html(tag.get("term", ""))
            for tag in tags
            if isinstance(tag, dict) and tag.get("term")
        ]
        category_slug = None
        for term in tag_terms:
            category_slug = normalize_category_slug(term)
            if category_slug:
                break

        # Use full untruncated summary + tags + title for accurate matching!
        source_text = " ".join(
            part for part in [title, full_summary, " ".join(tag_terms)] if part
        )
        entries.append(
            FeedEntry(
                item_key=item_key,
                title=title,
                link=link,
                author=author,
                summary_full=full_summary,
                summary_preview=summary_preview,
                published_at=format_datetime(published_raw, tz_name=tz_name),
                source_text=source_text,
                category_slug=category_slug,
                category_name=category_label(category_slug),
            )
        )

    return FeedFetchResult(feed_title=feed_title, entries=entries, not_modified=False)


class FeedClient:
    """Persistent aiohttp RSS client with ETag/Last-Modified caching and proxy support."""

    def __init__(
        self,
        timeout_seconds: int,
        max_entries_per_feed: int,
        *,
        proxy_url: str | None = None,
        summary_preview_length: int = 180,
        tz_name: str = "Asia/Shanghai",
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self.max_entries_per_feed = max_entries_per_feed
        self.proxy_url = proxy_url
        self.summary_preview_length = summary_preview_length
        self.tz_name = tz_name
        self._session: aiohttp.ClientSession | None = None
        self._etag_cache: dict[str, str] = {}
        self._last_modified_cache: dict[str, str] = {}

    def _is_socks_proxy(self) -> bool:
        if not self.proxy_url:
            return False
        return self.proxy_url.lower().startswith(("socks4://", "socks5://", "socks5h://", "socks4a://"))

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is not None and not self._session.closed:
            return self._session

        timeout = aiohttp.ClientTimeout(total=self.timeout_seconds)
        headers = {"User-Agent": "DouSeek/2.0 (+https://github.com/doubyte/DouSeek)"}
        connector = None
        if self._is_socks_proxy():
            try:
                from aiohttp_socks import ProxyConnector

                connector = ProxyConnector.from_url(self.proxy_url)
            except ImportError as exc:
                raise RuntimeError(
                    "配置了 SOCKS 代理，但未安装 aiohttp-socks，请安装 requirements.txt 中的依赖。"
                ) from exc

        self._session = aiohttp.ClientSession(
            timeout=timeout,
            headers=headers,
            connector=connector,
        )
        return self._session

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    def clear_cache(self, url: str | None = None) -> None:
        if url is None:
            self._etag_cache.clear()
            self._last_modified_cache.clear()
        else:
            self._etag_cache.pop(url, None)
            self._last_modified_cache.pop(url, None)

    async def fetch(self, url: str, *, use_cache: bool = True) -> FeedFetchResult:
        session = await self._get_session()
        request_headers: dict[str, str] = {}
        if use_cache:
            if url in self._etag_cache:
                request_headers["If-None-Match"] = self._etag_cache[url]
            if url in self._last_modified_cache:
                request_headers["If-Modified-Since"] = self._last_modified_cache[url]

        request_kwargs: dict = {"headers": request_headers}
        if self.proxy_url and not self._is_socks_proxy():
            request_kwargs["proxy"] = self.proxy_url

        async with session.get(url, **request_kwargs) as response:
            if response.status == 304:
                return FeedFetchResult(feed_title=url, entries=[], not_modified=True)
            response.raise_for_status()
            raw = await response.read()
            etag = response.headers.get("ETag")
            last_modified = response.headers.get("Last-Modified")
            if etag:
                self._etag_cache[url] = etag
            if last_modified:
                self._last_modified_cache[url] = last_modified

        return parse_feed_bytes(
            raw,
            url=url,
            max_entries_per_feed=self.max_entries_per_feed,
            summary_preview_length=self.summary_preview_length,
            tz_name=self.tz_name,
        )
