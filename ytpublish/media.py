"""Find freely licensed photos for each slide.

Source: Wikimedia Commons, which has openly licensed photos of most
politicians, places, flags, buildings and tech products. Only public-domain
and Creative Commons (CC0 / CC BY / CC BY-SA) files are used, and the author
and licence are credited on screen and in the description.

Optional: with PEXELS_API_KEY set, Pexels stock photos are tried as well
(free licence, no attribution required) for generic scenes.
"""
from __future__ import annotations

import io
import json
import os
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

UA = "ytpublish/0.3 (automated news shorts; contact via GitHub repo)"
COMMONS = "https://commons.wikimedia.org/w/api.php"
PEOPLE_HINTS = re.compile(r"portrait|headshot|official photo|selfie|\blogo\b", re.I)
OK_LICENSES = re.compile(r"^(cc0|public domain|pd|cc by(-sa)?( \d\.\d)?)", re.I)


@dataclass
class Photo:
    image: Image.Image
    credit: str      # e.g. "Photo: Jane Doe, CC BY-SA 4.0, Wikimedia Commons"
    source_url: str


def _get(url: str, timeout: int = 20) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _clean(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html or "")).strip()


def commons_search(query: str, limit: int = 8) -> list[Photo]:
    params = {
        "action": "query", "format": "json", "generator": "search",
        "gsrsearch": f"{query} filetype:bitmap", "gsrnamespace": "6", "gsrlimit": str(limit),
        "prop": "imageinfo", "iiprop": "url|extmetadata|size", "iiurlwidth": "1600",
    }
    data = json.loads(_get(COMMONS + "?" + urllib.parse.urlencode(params)))
    pages = sorted(data.get("query", {}).get("pages", {}).values(), key=lambda p: p.get("index", 99))
    out = []
    for p in pages:
        info = (p.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata", {})
        lic = _clean(meta.get("LicenseShortName", {}).get("value", ""))
        if not OK_LICENSES.match(lic):
            continue
        if PEOPLE_HINTS.search(p.get("title", "")):
            continue  # official portraits and headshots: the channel avoids photos of people
        if info.get("width", 0) < 800 or info.get("height", 0) < 500:
            continue
        artist = _clean(meta.get("Artist", {}).get("value", "")) or "Unknown"
        try:
            img = Image.open(io.BytesIO(_get(info["thumburl"]))).convert("RGB")
        except Exception:
            continue
        out.append(Photo(img, f"Photo: {artist[:40]}, {lic}, Wikimedia Commons", info.get("descriptionurl", "")))
        if len(out) >= 2:
            break
    return out


def pexels_search(query: str) -> list[Photo]:
    key = os.environ.get("PEXELS_API_KEY")
    if not key:
        return []
    url = "https://api.pexels.com/v1/search?" + urllib.parse.urlencode(
        {"query": query, "orientation": "portrait", "per_page": 3})
    req = urllib.request.Request(url, headers={"Authorization": key, "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.loads(r.read())
    out = []
    for p in data.get("photos", [])[:1]:
        img = Image.open(io.BytesIO(_get(p["src"]["large2x"]))).convert("RGB")
        out.append(Photo(img, f"Photo: {p.get('photographer', 'Pexels')}, Pexels", p.get("url", "")))
    return out


def photos_for(queries: list[str], cache_dir: Path | None = None) -> list[Photo | None]:
    """One photo per slide query; avoids repeating the same file twice in a row."""
    results: list[Photo | None] = []
    used: set[str] = set()
    for q in queries:
        photo = None
        if q:
            for finder in (commons_search, pexels_search):
                try:
                    for cand in finder(q):
                        if cand.source_url not in used:
                            photo = cand
                            break
                except Exception as exc:
                    print(f"[media] {finder.__name__}({q!r}) failed: {exc}")
                if photo:
                    break
        if photo:
            used.add(photo.source_url)
            print(f"[media] {q!r} -> {photo.source_url}")
        else:
            print(f"[media] {q!r} -> no free photo, using graphic background")
        results.append(photo)
    return results
