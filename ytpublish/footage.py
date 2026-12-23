"""Find moving footage (and photos as a backup) from free archives.

Sources: Pexels stock video when PEXELS_API_KEY is set, NASA's video and image
library (public domain), and Wikimedia Commons (open licences, credited).
Long videos are sampled at several moments, so the caller can choose the moment.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from . import media
from .media import COMMONS, OK_LICENSES, PEOPLE_HINTS, _clean, _get, _pexels, commons_search, nasa_search

MOMENTS = 3          # frames looked at per video
MAX_SECONDS = 900    # skip press conferences and full broadcasts
TALKY = re.compile(r"interview|press|briefing|conference|panel|podcast|lecture|this week|live shot|webinar|town hall|b-roll of people", re.I)


_wiki_lock, _file_lock, _wiki_last = threading.Lock(), threading.Lock(), [0.0]


def _polite_get(url: str, timeout: int = 20, _raw=media._get) -> bytes:
    """Wikimedia allows only gentle use: one request at a time, spaced out, waiting when told to."""
    if "wikimedia.org" not in url:
        return _raw(url, timeout)
    with _wiki_lock:
        for attempt in range(4):
            time.sleep(max(0.0, _wiki_last[0] + 1.0 - time.time()))
            _wiki_last[0] = time.time()
            try:
                return _raw(url, timeout)
            except urllib.error.HTTPError as exc:
                if exc.code != 429 or attempt == 3:
                    raise
                wait = exc.headers.get("Retry-After", "")
                time.sleep(min(30, int(wait) if wait.isdigit() else 5 * (attempt + 1)))
    raise RuntimeError("unreachable")


@dataclass
class Clip:
    url: str             # media file ("" for stills)
    page: str            # where a person can see it
    title: str
    credit: str
    frame: Image.Image
    is_video: bool
    at: float = 0.0      # moment in the video
    still: str = ""      # image file, for stills
    focus: float = 0.5   # where the subject is, left to right, so the tall crop keeps it

    @property
    def key(self) -> tuple:
        return (self.page, round(self.at))


def _local(url: str) -> str:
    """Wikimedia videos are downloaded once, gently; NASA and Pexels files are streamed."""
    if "wikimedia.org" not in url:
        return url
    media.CACHE.mkdir(parents=True, exist_ok=True)
    path = media.CACHE / (hashlib.sha1(url.encode()).hexdigest()[:16] + Path(urllib.parse.urlparse(url).path).suffix)
    with _file_lock:
        if not path.exists():
            path.write_bytes(_polite_get(url, 90))
    return str(path)


def _probe(url: str) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", url],
                       capture_output=True, text=True, errors="replace", timeout=40)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def _frame(url: str, at: float) -> Image.Image | None:
    r = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", f"{at:.2f}", "-i", url, "-frames:v", "1",
                        "-vf", "scale=640:-2", "-f", "image2", "-c:v", "mjpeg", "-"], capture_output=True, timeout=60)
    try:
        return Image.open(io.BytesIO(r.stdout)).convert("RGB")
    except Exception:
        return None


def _sample(url: str, page: str, title: str, credit: str) -> list[Clip]:
    try:
        path = _local(url)
    except Exception as exc:
        print(f"[footage] could not download {url}: {exc}")
        return []
    dur = _probe(path)
    if not dur:
        print(f"[footage] could not open {url}")
    if dur < 3 or dur > MAX_SECONDS:
        return []
    out = []
    for k in range(MOMENTS if dur > 12 else 1):
        at = dur * (0.2 + 0.3 * k) if dur > 12 else dur * 0.2
        im = _frame(path, at)
        if im is not None:
            out.append(Clip(url, page, title, credit, im, True, at))
    return out


def nasa_videos(query: str, limit: int = 3) -> list[Clip]:
    q = urllib.parse.urlencode({"q": query, "media_type": "video"})
    items = json.loads(_get("https://images-api.nasa.gov/search?" + q)).get("collection", {}).get("items", [])
    out, taken = [], 0
    for it in items[:12]:
        meta = (it.get("data") or [{}])[0]
        title, nid = meta.get("title", ""), meta.get("nasa_id")
        if not nid or TALKY.search(title):
            continue
        assets = json.loads(_get(f"https://images-api.nasa.gov/asset/{urllib.parse.quote(nid)}"))
        hrefs = [a["href"].replace("http://", "https://") for a in assets.get("collection", {}).get("items", [])]
        pick = next((h for tag in ("~large.mp4", "~orig.mp4", "~medium.mp4") for h in hrefs if h.endswith(tag)), None)
        if not pick:
            continue
        clips = _sample(urllib.parse.quote(pick, safe=":/~%"), f"https://images.nasa.gov/details/{urllib.parse.quote(nid)}",
                        title, f"Video: NASA ({meta.get('center') or 'NASA'}), public domain")
        if clips:
            out += clips
            taken += 1
        if taken >= limit:
            break
    return out


def commons_videos(query: str, limit: int = 5) -> list[Clip]:
    params = {"action": "query", "format": "json", "generator": "search", "gsrsearch": f"{query} filetype:video",
              "gsrnamespace": "6", "gsrlimit": "10", "prop": "videoinfo",
              "viprop": "url|extmetadata|size|derivatives"}
    data = json.loads(_polite_get(COMMONS + "?" + urllib.parse.urlencode(params)))
    out, taken = [], 0
    for p in sorted(data.get("query", {}).get("pages", {}).values(), key=lambda p: p.get("index", 99)):
        info = (p.get("videoinfo") or [{}])[0]
        meta = info.get("extmetadata", {})
        lic = _clean(meta.get("LicenseShortName", {}).get("value", ""))
        title = p.get("title", "").replace("File:", "")
        if not OK_LICENSES.match(lic) or PEOPLE_HINTS.search(title) or TALKY.search(title):
            continue
        if min(info.get("width", 0), info.get("height", 0)) < 360:
            continue
        # A 1080p or 720p copy downloads faster than a huge original
        der = [d for d in info.get("derivatives", []) if 700 <= (d.get("height") or 0) <= 1100 and "webm" in d.get("type", "")]
        url = max(der, key=lambda d: d["height"])["src"] if der else info.get("url", "")
        if not der and info.get("size", 0) > 80e6:
            continue
        artist = _clean(meta.get("Artist", {}).get("value", "")) or "Unknown"
        clips = _sample(url, info.get("descriptionurl", ""), title, f"Video: {artist[:36]}, {lic}, Wikimedia Commons")
        if clips:
            out += clips
            taken += 1
        if taken >= limit:
            break
    return out


def pexels_videos(query: str, limit: int = 4) -> list[Clip]:
    data = _pexels("videos/search", {"query": query, "orientation": "portrait", "per_page": limit, "size": "medium"})
    out = []
    for v in data.get("videos", []):
        files = [f for f in v.get("video_files", []) if f.get("file_type") == "video/mp4" and (f.get("height") or 0) >= 1280]
        if files:
            f = min(files, key=lambda f: abs((f.get("height") or 0) - 1920))
            out += _sample(f["link"], v.get("url", ""), v.get("url", "").rstrip("/").split("/")[-1],
                           f"Video: {(v.get('user') or {}).get('name', 'Pexels')[:36]}, Pexels")[:1]
    return out


def commons_photos(query: str) -> list:
    return commons_search(query, get=_polite_get)


def _stills(finder, query: str) -> list[Clip]:
    return [Clip("", p.source_url, query, p.credit, p.image, False, 0.0, p.file_url) for p in finder(query)]


_cache: dict[tuple, list[Clip]] = {}


def _search(finder, query: str, stills: bool = False) -> list[Clip]:
    key = (finder.__name__, query.lower())
    if key not in _cache:
        _cache[key] = _stills(finder, query) if stills else finder(query)
    return _cache[key]


def candidates(searches: list[str], category: str, enough: int = 10) -> list[Clip]:
    """Videos for every search first, then photos if there aren't many videos."""
    space = category in ("space", "science")
    out: list[Clip] = []
    finders = [pexels_videos, commons_videos] + ([nasa_videos] if space else [])
    photos = ([nasa_search] if space else []) + [commons_photos]
    for q in searches:
        for f in finders:
            if len(out) >= enough:
                break
            try:
                out += _search(f, q)
            except Exception as exc:
                print(f"[footage] {f.__name__}({q!r}): {exc}")
    for q in searches[:2]:
        for f in photos:
            try:
                out += _search(f, q, stills=True)
            except Exception as exc:
                print(f"[footage] {f.__name__}({q!r}): {exc}")
    seen, uniq = set(), []
    for c in out:
        if c.key not in seen:
            seen.add(c.key)
            uniq.append(c)
    return uniq[:18]


def _steady_start(path: Path, want: float, near: float) -> float:
    """Start of a stretch without an edit in it, as close to `near` as possible."""
    r = subprocess.run(["ffmpeg", "-i", str(path), "-vf", "scale=320:-2,select='gt(scene,0.3)',showinfo", "-f", "null", "-"],
                       capture_output=True, text=True, errors="replace")
    cuts = [float(x) for x in re.findall(r"pts_time:([\d.]+)", r.stderr)]
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", r.stderr)
    dur = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else want
    edges = [0.0] + cuts + [dur]
    spans = [(a + (0.05 if a else 0), b) for a, b in zip(edges, edges[1:])]
    fits = [(a, b) for a, b in spans if b - a >= want]
    if not fits:
        a, b = max(spans, key=lambda s: s[1] - s[0])
        return a
    a, b = min(fits, key=lambda s: 0 if s[0] <= near <= s[1] else min(abs(s[0] - near), abs(s[1] - near)))
    return min(max(near, a), b - want)


def make_clip(c: Clip, frames: int, out: Path, w: int, h: int, fps: int, seed: int) -> Path:
    """A silent w x h clip of exactly `frames` frames."""
    secs = frames / fps
    enc = ["-frames:v", str(frames), "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "16",
           "-pix_fmt", "yuv420p", "-r", str(fps), str(out)]
    grade = "eq=contrast=1.08:saturation=1.15:gamma=1.03,unsharp=5:5:0.5"
    if c.is_video:
        lead = min(c.at, 4.0)
        seg = out.with_suffix(".seg.mp4")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{c.at - lead:.2f}", "-t", f"{lead + secs + 5:.2f}",
                        "-i", _local(c.url), "-an", "-vf", "scale='min(1920,iw)':-2", "-c:v", "libx264", "-preset", "veryfast",
                        "-crf", "16", "-pix_fmt", "yuv420p", str(seg)], check=True, timeout=240)
        start = _steady_start(seg, secs + 0.1, lead)
        zoom = f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h}:x='max(0,min(iw-ow,iw*{c.focus:.2f}-ow/2))'"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{start:.3f}", "-i", str(seg), "-vf",
                        f"fps={fps},{zoom},{grade},tpad=stop_mode=clone:stop_duration=6"] + enc, check=True)
        return out
    still = out.with_suffix(".jpg")
    im = c.frame
    s = max(2 * w / im.width, 2 * h / im.height)
    im = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
    x, y = int(max(0, min(im.width - 2 * w, im.width * c.focus - w))), (im.height - 2 * h) // 2
    im.crop((x, y, x + 2 * w, y + 2 * h)).save(still, quality=93)
    z = f"1+0.10*on/{frames}" if seed % 2 == 0 else f"1.10-0.10*on/{frames}"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(still), "-vf",
                    f"zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps={fps},{grade}"] + enc,
                   check=True)
    return out
