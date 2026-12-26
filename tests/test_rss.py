from __future__ import annotations

from app.rss import FeedClient, parse_feed_bytes

SAMPLE_RSS = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
  <channel>
    <title>NodeSeek</title>
    <item>
      <guid>post-101</guid>
      <title>测试长帖</title>
      <link>https://www.nodeseek.com/post-101-1</link>
      <dc:creator>test_author</dc:creator>
      <category>trade</category>
      <pubDate>Sat, 26 Dec 2026 02:00:00 GMT</pubDate>
      <description><![CDATA[<p>{"填充内容" * 120} 尾部关键词SECRET_TOKEN</p>]]></description>
    </item>
    <item>
      <guid>post-102</guid>
      <title>第二条帖子</title>
      <link>https://www.nodeseek.com/post-102-1</link>
      <category>tech</category>
      <description>普通内容</description>
    </item>
  </channel>
</rss>
""".encode("utf-8")


def test_parse_feed_preserves_full_text_and_truncates_preview():
    result = parse_feed_bytes(
        SAMPLE_RSS,
        url="https://rss.nodeseek.com/",
        max_entries_per_feed=0,
        summary_preview_length=50,
    )
    assert len(result.entries) == 2
    first = result.entries[0]
    assert first.author == "test_author"
    assert first.category_slug == "trade"
    assert first.category_name == "交易"
    assert "SECRET_TOKEN" in first.source_text
    assert len(first.summary_preview) <= 50
    assert "SECRET_TOKEN" not in first.summary_preview


async def test_feed_client_etag_304_caching():
    calls: list[dict] = []

    class FakeResponse:
        def __init__(self, status: int, body: bytes, headers: dict):
            self.status = status
            self._body = body
            self.headers = headers

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def raise_for_status(self):
            if self.status >= 400:
                raise RuntimeError(f"HTTP {self.status}")

        async def read(self):
            return self._body

    class FakeSession:
        closed = False

        def get(self, url, **kwargs):
            calls.append(kwargs.get("headers", {}))
            if len(calls) == 1:
                return FakeResponse(
                    200,
                    SAMPLE_RSS,
                    {"ETag": '"v1"', "Last-Modified": "Sat, 26 Dec 2026 02:00:00 GMT"},
                )
            return FakeResponse(304, b"", {})

        async def close(self):
            self.closed = True

    client = FeedClient(timeout_seconds=10, max_entries_per_feed=30)
    client._session = FakeSession()  # type: ignore[assignment]

    res1 = await client.fetch("https://rss.nodeseek.com/")
    assert res1.not_modified is False
    assert len(res1.entries) == 2

    res2 = await client.fetch("https://rss.nodeseek.com/")
    assert res2.not_modified is True
    assert res2.entries == []
    assert calls[1]["If-None-Match"] == '"v1"'
    assert calls[1]["If-Modified-Since"] == "Sat, 26 Dec 2026 02:00:00 GMT"

    await client.close()
