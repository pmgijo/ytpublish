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

PAGES = ["https://freepd.com/upbeat.php", "https://freepd.com/electronic.php", "https://freepd.com/world.php"]
OUT = Path(__file__).resolve().parent.parent / "music"
WANT = 12
UA = "ytpublish/0.4 (music fetch)"


def get(url: str, timeout: int = 60) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def main() -> None:
    OUT.mkdir(exist_ok=True)
    have = list(OUT.glob("*.mp3"))
    if len(have) >= WANT:
        print(f"[music] {len(have)} tracks cached")
        return
    links: list[str] = []
    for page in PAGES:
        try:
            html = get(page).decode("utf-8", "ignore")
        except Exception as exc:
            print(f"[music] skip {page}: {exc}")
            continue
        for href in re.findall(r'["\']([^"\']+\.mp3)["\']', html):
            url = urllib.parse.urljoin(page, href)
            if url not in links:
                links.append(url)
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
