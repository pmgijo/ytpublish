"""Fetch the latest stories from RSS feeds and rank what is trending.

"Trending" here means: recent, and covered by several outlets at once.
A story that three newsrooms are all running in the last few hours is far
more likely to be the thing people are searching for than a one-off item.
"""
from __future__ import annotations

import calendar
import html
import re
import time
from dataclasses import dataclass, field

import feedparser

STOPWORDS = set(
    """a an the and or but of to in on for with at by from as is are was were be been
    it its this that these those after over into about amid says said new how why what
    who will can could would than up out more not no his her their they he she we you""".split()
)


@dataclass
class Story:
    title: str
    summary: str
    link: str
    source: str
    category: str
    published: float  # unix seconds
    related: list["Story"] = field(default_factory=list)
    score: float = 0.0

    @property
    def tokens(self) -> set[str]:
        words = re.findall(r"[a-z0-9']+", self.title.lower())
        return {w for w in words if w not in STOPWORDS and len(w) > 2}

    def key(self) -> str:
        return re.sub(r"[^a-z0-9]+", "-", self.title.lower()).strip("-")[:80]


def _clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def _source_name(feed, url: str) -> str:
    title = (feed.feed.get("title") or "").strip()
    if title:
        return title.split(" - ")[0].split("|")[0].strip()
    return re.sub(r"^https?://(www\.)?", "", url).split("/")[0]


def fetch_stories(feeds: dict[str, list[str]], max_age_hours: float) -> list[Story]:
    now = time.time()
    stories: list[Story] = []
    for category, urls in feeds.items():
        for url in urls:
            try:
                feed = feedparser.parse(url, agent="ytpublish/0.1 (+news shorts bot)")
            except Exception as exc:  # network errors etc.
                print(f"[news] skip {url}: {exc}")
                continue
            source = _source_name(feed, url)
            for entry in feed.entries[:40]:
                parsed = entry.get("published_parsed") or entry.get("updated_parsed")
                published = calendar.timegm(parsed) if parsed else now
                if now - published > max_age_hours * 3600:
                    continue
                title = _clean(entry.get("title", ""))
                # Google News titles end with " - Outlet"; keep the outlet as source.
                src = source
                if "news.google.com" in url and " - " in title:
                    title, src = title.rsplit(" - ", 1)
                if not title:
                    continue
                stories.append(
                    Story(
                        title=title,
                        summary=_clean(entry.get("summary", ""))[:600],
                        link=entry.get("link", ""),
                        source=src,
                        category=category,
                        published=published,
                    )
                )
    print(f"[news] fetched {len(stories)} recent stories")
    return stories


def _similar(a: Story, b: Story) -> bool:
    ta, tb = a.tokens, b.tokens
    if not ta or not tb:
        return False
    overlap = len(ta & tb)
    return overlap >= 3 or overlap / min(len(ta), len(tb)) >= 0.5


def rank(stories: list[Story], skip_keywords: list[str], already_done: set[str]) -> list[Story]:
    """Cluster near-duplicate headlines and score each cluster."""
    now = time.time()
    skip = [re.compile(rf"\b{re.escape(k.lower())}\b") for k in skip_keywords]
    clusters: list[Story] = []
    for s in sorted(stories, key=lambda s: -s.published):
        text = (s.title + " " + s.summary).lower()
        if any(k.search(text) for k in skip):
            continue
        for lead in clusters:
            if _similar(lead, s):
                lead.related.append(s)
                break
        else:
            clusters.append(s)

    for c in clusters:
        sources = {c.source} | {r.source for r in c.related}
        age_h = (now - c.published) / 3600
        # More outlets = more trending; newer = better. Weights are a GUESS.
        c.score = len(sources) * 3.0 + len(c.related) * 0.5 - age_h * 0.4
        # Single-outlet science/space/nature stories rarely cluster, so give
        # them a head start; the Claude picker makes the final call.
        if c.category in ("science", "space", "nature", "amazing", "ai"):
            c.score += 2.0
    ranked = [c for c in clusters if c.key() not in already_done]
    ranked.sort(key=lambda c: -c.score)
    return ranked


def story_brief(story: Story) -> str:
    """Plain-text brief of a story cluster, handed to the script writer."""
    lines = [f"CATEGORY: {story.category}", ""]
    for i, s in enumerate([story] + story.related[:6], 1):
        lines.append(f"[{i}] {s.source}: {s.title}")
        if s.summary:
            lines.append(f"    {s.summary}")
        lines.append(f"    {s.link}")
    return "\n".join(lines)
