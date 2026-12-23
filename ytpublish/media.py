"""Find visuals for each slide: stock video clips, NASA images, free photos.

Order of preference for each slide:
1. Pexels stock video (needs PEXELS_API_KEY; free licence, commercial use OK,
   no attribution required, credited anyway) - moving footage looks best.
2. NASA Image Library for space and science stories (public domain).
3. Wikimedia Commons photos (public domain / CC0 / CC BY / CC BY-SA, credited).
4. Pexels stock photo.
Photos of people and logos are avoided.
"""
from __future__ import annotations

import io
import json
import os
import re
import subprocess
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
    video: Path | None = None   # optional clip; `image` is then its first frame
    file_url: str = ""          # where the image itself was downloaded from


CACHE = Path(os.environ.get("YTPUBLISH_CACHE", "/tmp/ytpublish-media"))


def _get(url: str, timeout: int = 20) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _clean(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html or "")).strip()


def commons_search(query: str, limit: int = 8, get=_get) -> list[Photo]:
    params = {
        "action": "query", "format": "json", "generator": "search",
        "gsrsearch": f"{query} filetype:bitmap", "gsrnamespace": "6", "gsrlimit": str(limit),
        "prop": "imageinfo", "iiprop": "url|extmetadata|size", "iiurlwidth": "1600",
    }
    data = json.loads(get(COMMONS + "?" + urllib.parse.urlencode(params)))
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
        if info.get("width", 0) < 1200 or info.get("height", 0) < 800:
            continue
        artist = _clean(meta.get("Artist", {}).get("value", "")) or "Unknown"
        try:
            img = Image.open(io.BytesIO(get(info["thumburl"]))).convert("RGB")
        except Exception:
            continue
        out.append(Photo(img, f"Photo: {artist[:40]}, {lic}, Wikimedia Commons", info.get("descriptionurl", ""),
                         file_url=info["thumburl"]))
        if len(out) >= 2:
            break
    return out


def _pexels(path: str, params: dict) -> dict:
    key = os.environ.get("PEXELS_API_KEY")
    if not key:
        return {}
    url = f"https://api.pexels.com/{path}?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Authorization": key, "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def pexels_videos(query: str) -> list[Photo]:
    """Portrait stock clips, downloaded at about 1080p."""
    data = _pexels("videos/search", {"query": query, "orientation": "portrait", "per_page": 5, "size": "medium"})
    out = []
    for v in data.get("videos", []):
        if v.get("duration", 0) < 4:
            continue
        files = [f for f in v.get("video_files", [])
                 if f.get("file_type") == "video/mp4" and (f.get("height") or 0) >= 1280
                 and (f.get("height") or 0) > (f.get("width") or 0)]
        if not files:
            continue
        f = min(files, key=lambda f: abs((f.get("height") or 0) - 1920))
        CACHE.mkdir(parents=True, exist_ok=True)
        clip = CACHE / f"pexels-{v['id']}.mp4"
        if not clip.exists():
            clip.write_bytes(_get(f["link"], timeout=60))
        still = CACHE / f"pexels-{v['id']}.jpg"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "0.5", "-i", str(clip),
                        "-frames:v", "1", str(still)], check=True)
        who = (v.get("user") or {}).get("name", "Pexels")
        out.append(Photo(Image.open(still).convert("RGB"), f"Video: {who[:40]}, Pexels", v.get("url", ""), clip))
        if len(out) >= 2:
            break
    return out


def pexels_photos(query: str) -> list[Photo]:
    data = _pexels("v1/search", {"query": query, "orientation": "portrait", "per_page": 3})
    out = []
    for p in data.get("photos", [])[:2]:
        img = Image.open(io.BytesIO(_get(p["src"]["large2x"]))).convert("RGB")
        out.append(Photo(img, f"Photo: {p.get('photographer', 'Pexels')[:40]}, Pexels", p.get("url", "")))
    return out


def nasa_search(query: str) -> list[Photo]:
    """NASA Image and Video Library: high-res, public domain."""
    url = "https://images-api.nasa.gov/search?" + urllib.parse.urlencode({"q": query, "media_type": "image"})
    items = json.loads(_get(url)).get("collection", {}).get("items", [])
    out = []
    for it in items[:6]:
        meta = (it.get("data") or [{}])[0]
        if PEOPLE_HINTS.search(meta.get("title", "")) or "portrait" in " ".join(meta.get("keywords", [])).lower():
            continue
        words = {w for w in re.findall(r"[a-z0-9]+", query.lower()) if len(w) > 2}
        text = (meta.get("title", "") + " " + " ".join(meta.get("keywords", []))).lower()
        if words and sum(w in text for w in words) < max(1, len(words) - 1):
            continue  # NASA search is loose; keep only images whose title/keywords match the query
        if re.search(r"wildlife|bird|turtle|alligator", text) and not re.search(r"wildlife|bird|turtle|alligator", query.lower()):
            continue
        nasa_id = meta.get("nasa_id")
        if not nasa_id:
            continue
        assets = json.loads(_get(f"https://images-api.nasa.gov/asset/{urllib.parse.quote(nasa_id)}"))
        hrefs = [a["href"] for a in assets.get("collection", {}).get("items", [])]
        pick = next((h for h in hrefs if "~large.jpg" in h), None) or next((h for h in hrefs if "~orig.jpg" in h), None)
        if not pick:
            continue
        try:
            img = Image.open(io.BytesIO(_get(pick.replace("http://", "https://"), timeout=40))).convert("RGB")
        except Exception:
            continue
        if img.width < 1000 or img.height < 700:
            continue
        center = meta.get("center") or "NASA"
        out.append(Photo(img, f"Image: NASA ({center}), public domain", f"https://images.nasa.gov/details/{nasa_id}",
                         file_url=pick.replace("http://", "https://")))
        if len(out) >= 2:
            break
    return out


def photos_for(queries: list[str], broll: list[str] | None = None, category: str = "") -> list[Photo | None]:
    """One visual per slide; avoids repeating the same file twice."""
    broll = broll or [""] * len(queries)
    results: list[Photo | None] = []
    used: set[str] = set()
    for q, b in zip(queries, broll):
        b = b or q
        plan = [(pexels_videos, b)]
        if category in ("space", "science"):
            plan.append((nasa_search, q))
        plan += [(commons_search, q), (pexels_photos, b)]
        photo = None
        for finder, query in plan:
            if not query:
                continue
            try:
                for cand in finder(query):
                    if cand.source_url not in used:
                        photo = cand
                        break
            except Exception as exc:
                print(f"[media] {finder.__name__}({query!r}) failed: {exc}")
            if photo:
                break
        if photo:
            used.add(photo.source_url)
            kind = "video" if photo.video else "photo"
            print(f"[media] {q!r} / {b!r} -> {kind} {photo.source_url}")
        else:
            print(f"[media] {q!r} -> nothing found, using graphic background")
        results.append(photo)
    return results
