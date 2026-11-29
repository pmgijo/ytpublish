"""Download a small set of royalty-free background tracks into music/.

Source: FreePD.com, whose music is released into the public domain (CC0):
free for commercial use, no attribution required. Runs on GitHub Actions
(cached), and is safe to re-run: existing files are kept, failures skipped.
"""
from __future__ import annotations

import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

HOME = "https://freepd.com/"
# Category pages whose names suggest an upbeat, news-friendly mood come first.
PREFER = ("upbeat", "electronic", "happy", "pop", "world", "scoring", "comedy")
OUT = Path(__file__).resolve().parent.parent / "music"
WANT = 12
UA = "ytpublish/0.4 (music fetch)"
# `--calm` fills music-grace/ for the Daily Grace channel, from gentle categories only.
CALM = "--calm" in sys.argv
if CALM:
    PREFER = ("romantic", "scoring", "piano", "classical", "ambient", "relax", "meditat", "inspir")
    OUT = OUT.parent / "music-grace"
    WANT = 8


def get(url: str, timeout: int = 60) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def page_links(url: str) -> tuple[list[str], list[str]]:
    html = get(url).decode("utf-8", "ignore")
    hrefs = [urllib.parse.urljoin(url, h) for h in re.findall(r'href=["\']([^"\'#]+)["\']', html)]
    hrefs += [urllib.parse.urljoin(url, h) for h in re.findall(r'["\']([^"\']+\.mp3)["\']', html)]
    mp3s = [h for h in hrefs if h.lower().endswith(".mp3")]
    pages = [h for h in hrefs if h.startswith(HOME) and not h.lower().endswith(".mp3") and h != url]
    return list(dict.fromkeys(mp3s)), list(dict.fromkeys(pages))


def main() -> None:
    OUT.mkdir(exist_ok=True)
    have = list(OUT.glob("*.mp3"))
    if len(have) >= WANT:
        print(f"[music] {len(have)} tracks cached")
        return
    links: list[str] = []
    try:
        mp3s, pages = page_links(HOME)
    except Exception as exc:
        print(f"[music] cannot reach {HOME}: {exc}")
        return
    if not CALM:
        links += mp3s
    else:
        pages = [p for p in pages if any(w in p.lower() for w in PREFER)]
    pages.sort(key=lambda p: (not any(w in p.lower() for w in PREFER), p))
    print(f"[music] {len(pages)} pages on the home page: {pages[:12]}")
    for page in pages[:10]:
        try:
            more, _ = page_links(page)
            links += [m for m in more if m not in links]
        except Exception as exc:
            print(f"[music] skip {page}: {exc}")
    print(f"[music] found {len(links)} tracks")
    for url in links:
        if len(list(OUT.glob("*.mp3"))) >= WANT:
            break
        name = re.sub(r"[^A-Za-z0-9._-]+", "_", urllib.parse.unquote(url.rsplit("/", 1)[-1]))
        dest = OUT / name
        if dest.exists():
            continue
        try:
            data = get(url)
            if len(data) > 200_000:
                dest.write_bytes(data)
                print(f"[music] + {name}")
        except Exception as exc:
            print(f"[music] skip {url}: {exc}")
    print(f"[music] {len(list(OUT.glob('*.mp3')))} tracks ready")


if __name__ == "__main__":
    sys.exit(main())
