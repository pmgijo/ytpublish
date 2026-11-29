"""Render a vertical 9:16 Short.

Look: full-bleed news photos with slow Ken Burns motion and a cinematic
grade, three slide layouts (headline, giant count-up stat, quote), words
that slam in one by one with key words coloured, glitch + flash transitions
with a camera punch, film grain, bold TikTok-style captions, and a
story-style progress bar.

Frames are drawn with Pillow and piped straight into ffmpeg.
"""
from __future__ import annotations

import math
import random
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from .script import ShortScript
from .voice import SlideTiming

FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"
FONT_CANDIDATES = {
    "black": ["Inter-Black.otf", "/usr/share/fonts/opentype/inter/Inter-Black.otf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
    "bold": ["Inter-Bold.otf", "/usr/share/fonts/opentype/inter/Inter-Bold.otf",
             "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
    "medium": ["Inter-Medium.otf", "/usr/share/fonts/opentype/inter/Inter-Medium.otf",
               "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"],
    "italic": ["Inter-BlackItalic.otf", "/usr/share/fonts/opentype/inter/Inter-BlackItalic.otf",
               "/usr/share/fonts/truetype/dejavu/DejaVuSans-BoldOblique.ttf"],
}
EMOJI_FONT = "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf"

# Colour themes per category: (top colour, bottom colour, accent)
THEMES = {
    "politics": ((28, 18, 74), (120, 18, 40), (255, 64, 64)),
    "world": ((6, 40, 74), (8, 96, 110), (255, 196, 0)),
    "tech": ((10, 14, 40), (20, 70, 140), (0, 220, 255)),
    "ai": ((24, 6, 52), (70, 20, 140), (180, 255, 60)),
    "science": ((4, 30, 60), (10, 110, 120), (60, 255, 200)),
    "space": ((4, 4, 24), (40, 20, 110), (255, 140, 40)),
    "nature": ((8, 40, 20), (30, 110, 50), (190, 255, 80)),
    "amazing": ((40, 8, 60), (150, 30, 110), (255, 210, 0)),
}
CAPTION_YELLOW = (255, 225, 40)
SAFE_X = 70          # left margin
SAFE_RIGHT = 150     # Shorts buttons sit on the right
CAPTION_Y = 1300     # captions sit above the Shorts UI at the bottom
ENTER = 0.26         # seconds for a slide to punch in
GLITCH = 0.14        # seconds of RGB-split glitch on each cut
WORD_STAGGER = 0.065
WORD_IN = 0.16


def _font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    for name in FONT_CANDIDATES[kind]:
        p = Path(name) if name.startswith("/") else FONT_DIR / name
        if p.exists():
            return ImageFont.truetype(str(p), size)
    return ImageFont.load_default(size)


def _ease_out(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


def _ease_back(x: float) -> float:
    x = max(0.0, min(1.0, x))
    c1, c3 = 1.9, 2.9
    return 1 + c3 * (x - 1) ** 3 + c1 * (x - 1) ** 2


def _emoji(char: str, size: int) -> Image.Image | None:
    if not char or not Path(EMOJI_FONT).exists():
        return None
    try:
        f = ImageFont.truetype(EMOJI_FONT, 109)
        im = Image.new("RGBA", (180, 160), (0, 0, 0, 0))
        ImageDraw.Draw(im).text((10, 10), char, font=f, embedded_color=True)
        box = im.getbbox()
        if not box:
            return None
        im = im.crop(box)
        scale = size / max(im.size)
        return im.resize((int(im.width * scale), int(im.height * scale)), Image.LANCZOS)
    except Exception:
        return None


def _emphasis_tokens(text: str) -> list[tuple[str, bool]]:
    """Split a headline into (word, is_emphasised); *asterisks* can span words."""
    inside, out = False, []
    for raw in text.split():
        starts, ends = raw.startswith("*"), raw.rstrip(",.?!:;'\"").endswith("*")
        hot = inside or starts or ends
        if starts:
            inside = True
        if ends:
            inside = False
        out.append((raw.replace("*", ""), hot))
    return out


def _split_number(value: str):
    """'$4.2B' -> ('$', 4.2, 'B', 1 decimal). None if no number inside."""
    m = re.search(r"(\d[\d,]*\.?\d*)", value or "")
    if not m:
        return None
    num = m.group(1)
    decimals = len(num.split(".")[1]) if "." in num else 0
    return value[: m.start()], float(num.replace(",", "")), value[m.end():], decimals, "," in num


@dataclass
class WordBox:
    text: str
    x: int
    y: int
    hot: bool


@dataclass
class SlideArt:
    static: Image.Image
    words: list[WordBox]
    font: ImageFont.FreeTypeFont
    emoji: Image.Image | None
    stat: tuple | None          # (prefix, value, suffix, decimals, commas, x_center, y, font)
    bg: Image.Image | None      # graded photo, oversized for Ken Burns
    pan: tuple[float, float, float, float]  # start/end x and zoom factors
    credit: str


class Renderer:
    def __init__(self, script: ShortScript, timings: list[SlideTiming], channel: str,
                 width=1080, height=1920, fps=30, photos=None):
        self.s, self.t, self.channel = script, timings, channel
        self.W, self.H, self.fps = width, height, fps
        self.theme = THEMES.get(script.category, THEMES["world"])
        self.duration = timings[-1].end + 0.5
        self.photos = photos or [None] * len(script.slides)
        self.gradient_bg = self._gradient_background()
        self.overlay = self._overlay()
        self.grain = self._grain()
        self.art = [self._slide_art(i) for i in range(len(script.slides))]
        self.cap_font = _font("black", 82)
        self.cap_font_hot = _font("black", 96)
        self.rng = random.Random(1)
        self._clip, self._clip_idx = None, -1

    # ---------- static parts ----------
    def _gradient_background(self) -> Image.Image:
        W, H = int(self.W * 1.3), int(self.H * 1.2)
        top, bottom, accent = self.theme
        grad = Image.new("RGB", (1, H))
        for y in range(H):
            k = y / (H - 1)
            grad.putpixel((0, y), tuple(int(top[c] * (1 - k) + bottom[c] * k) for c in range(3)))
        bg = grad.resize((W, H)).convert("RGBA")
        blobs = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(blobs)
        rnd = random.Random(len(self.s.title))
        for _ in range(7):
            r = rnd.randint(220, 460)
            x, y = rnd.randint(0, W), rnd.randint(0, H)
            col = accent if rnd.random() < 0.45 else (255, 255, 255)
            d.ellipse((x - r, y - r, x + r, y + r), fill=col + (rnd.randint(22, 48),))
        bg = Image.alpha_composite(bg, blobs.filter(ImageFilter.GaussianBlur(120)))
        stripes = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        sd = ImageDraw.Draw(stripes)
        for i in range(-H, W, 160):
            sd.line((i, 0, i + H, H), fill=(255, 255, 255, 10), width=40)
        return Image.alpha_composite(bg, stripes).convert("RGB")

    def _overlay(self) -> Image.Image:
        """Dark gradients top and bottom so text pops on any photo, plus a vignette."""
        W, H = self.W, self.H
        a = Image.new("L", (1, H))
        for y in range(H):
            k = y / H
            top = max(0.0, 1 - k / 0.62) ** 1.3 * 215          # strong behind headline
            bot = max(0.0, (k - 0.55) / 0.45) ** 1.2 * 200      # behind captions
            a.putpixel((0, y), int(min(235, 70 + top + bot)))
        a = a.resize((W, H))
        vig = Image.new("L", (W, H), 0)
        ImageDraw.Draw(vig).ellipse((-W * 0.3, -H * 0.15, W * 1.3, H * 1.15), fill=255)
        vig = vig.filter(ImageFilter.GaussianBlur(180))
        a = ImageChops.add(a, Image.eval(vig, lambda v: (255 - v) // 3))
        ov = Image.new("RGBA", (W, H), (5, 5, 12, 0))
        ov.putalpha(a)
        return ov

    def _grain(self) -> list[Image.Image]:
        frames = []
        for seed in range(4):
            n = Image.effect_noise((self.W // 2, self.H // 2), 40).resize((self.W, self.H))
            frames.append(Image.merge("RGB", (n, n, n)))
        return frames

    def _grade(self, img: Image.Image) -> Image.Image:
        img = ImageEnhance.Contrast(img).enhance(1.15)
        img = ImageEnhance.Color(img).enhance(1.12)
        _, _, accent = self.theme
        tint = Image.new("RGB", img.size, accent)
        return Image.blend(img, tint, 0.07)

    def _prepare_photo(self, photo, i: int):
        """Scale the photo to cover the frame with room to pan; choose a pan direction."""
        if photo is None:
            return None, (0, 0, 1, 1)
        img = photo.image
        # Cover height with 12% headroom for zoom; width at least the frame
        scale = max(self.H * 1.12 / img.height, self.W * 1.12 / img.width)
        img = img.resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS)
        img = self._grade(img)
        rnd = random.Random(i * 7 + 3)
        spare = img.width - self.W / 1.0
        if spare > 200:  # wide photo: pan across it
            a, b = (0.15, 0.85) if rnd.random() < 0.5 else (0.85, 0.15)
        else:
            a = b = 0.5
        z0, z1 = (1.0, 1.09) if i % 2 == 0 else (1.09, 1.0)
        return img, (a, b, z0, z1)

    def _slide_art(self, i: int) -> SlideArt:
        slide = self.s.slides[i]
        _, _, accent = self.theme
        layout = (getattr(slide, "layout", "") or "headline").lower()
        layer = Image.new("RGBA", (self.W, self.H), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        max_w = self.W - SAFE_X - SAFE_RIGHT
        photo = self.photos[i] if i < len(self.photos) else None
        bg, pan = self._prepare_photo(photo, i)

        # Kicker pill with a pulsing dot
        kfont = _font("black", 46)
        ktext = slide.kicker.upper()
        kw = d.textlength(ktext, font=kfont)
        ky = 400
        d.rounded_rectangle((SAFE_X, ky, SAFE_X + kw + 90, ky + 84), radius=14, fill=accent + (255,))
        d.ellipse((SAFE_X + 24, ky + 30, SAFE_X + 48, ky + 54), fill=(10, 10, 20, 255))
        d.text((SAFE_X + 62, ky + 14), ktext, font=kfont, fill=(10, 10, 20))

        stat = None
        y0 = ky + 130
        if layout == "stat" and _split_number(getattr(slide, "stat_value", "")):
            sv = slide.stat_value
            size = 330
            while size > 120 and d.textlength(sv, font=_font("black", size)) > max_w:
                size -= 10
            sfont = _font("black", size)
            stat = (*_split_number(sv), SAFE_X, y0 - 20, sfont)
            y0 += int(size * 1.0)
            label = (getattr(slide, "stat_label", "") or "").upper()
            lf = _font("black", 58)
            line, lines = "", []
            for wd in label.split():
                if line and d.textlength(line + " " + wd, font=lf) > max_w:
                    lines.append(line)
                    line = wd
                else:
                    line = f"{line} {wd}".strip()
            lines.append(line)
            for ln in lines[:2]:
                d.text((SAFE_X, y0), ln, font=lf, fill=(255, 255, 255, 235))
                y0 += 70
            y0 += 40
            tokens = _emphasis_tokens(slide.headline)
            size_h, kind = 64, "bold"
        elif layout == "quote":
            qf = _font("black", 260)
            d.text((SAFE_X - 10, y0 - 70), "“", font=qf, fill=accent + (255,))
            y0 += 120
            tokens = _emphasis_tokens(slide.headline)
            size_h, kind = 92, "italic"
        else:
            tokens = _emphasis_tokens(slide.headline)
            size_h, kind = (128 if i == 0 else 112), "black"

        # Lay out headline words
        while True:
            font = _font(kind, size_h)
            space = d.textlength(" ", font=font)
            lh = int(size_h * 1.1)
            words, x, y = [], SAFE_X, y0
            for text, hot in tokens:
                w = d.textlength(text, font=font)
                if x > SAFE_X and x + w > SAFE_X + max_w:
                    x, y = SAFE_X, y + lh
                words.append(WordBox(text, int(x), int(y), hot))
                x += w + space
            bottom = y + lh
            if (bottom <= 1180 and all(d.textlength(t, font=font) <= max_w for t, _ in tokens)) or size_h <= 56:
                break
            size_h -= 6

        if layout == "quote" and getattr(slide, "stat_label", ""):
            d.text((SAFE_X, bottom + 20), "— " + slide.stat_label, font=_font("bold", 44),
                   fill=(255, 255, 255, 220))
        else:
            d.rectangle((SAFE_X, bottom + 22, SAFE_X + 180, bottom + 36), fill=accent + (255,))

        credit = photo.credit if photo else ""
        emoji = None if bg is not None else _emoji(getattr(slide, "emoji", ""), 230)
        return SlideArt(layer, words, font, emoji, stat, bg, pan, credit)

    # ---------- per-frame parts ----------
    def _slide_at(self, t: float) -> int:
        for i, st in enumerate(self.t):
            if t < st.end:
                return i
        return len(self.t) - 1

    def _video_frame(self, idx: int, since: float) -> Image.Image | None:
        photo = self.photos[idx] if idx < len(self.photos) else None
        if photo is None or getattr(photo, "video", None) is None:
            return None
        if self._clip_idx != idx:
            self._close_clip()
            vf = (f"scale={self.W}:{self.H}:force_original_aspect_ratio=increase,crop={self.W}:{self.H},"
                  f"fps={self.fps},eq=contrast=1.08:saturation=1.15")
            self._clip = subprocess.Popen(
                ["ffmpeg", "-loglevel", "error", "-stream_loop", "-1", "-i", str(photo.video), "-an",
                 "-vf", vf, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                stdout=subprocess.PIPE)
            self._clip_idx = idx
        size = self.W * self.H * 3
        buf = self._clip.stdout.read(size)
        if len(buf) < size:
            return None
        img = Image.frombytes("RGB", (self.W, self.H), buf)
        zoom = 1.0 + 0.07 * math.exp(-since * 7)  # punch on entry
        if zoom > 1.002:
            cw, ch = int(self.W / zoom), int(self.H / zoom)
            x, y = (self.W - cw) // 2, (self.H - ch) // 2
            img = img.crop((x, y, x + cw, y + ch)).resize((self.W, self.H), Image.BILINEAR)
        return img

    def _close_clip(self) -> None:
        if self._clip is not None:
            self._clip.stdout.close()
            self._clip.kill()
            self._clip.wait()
        self._clip, self._clip_idx = None, -1

    def _background(self, idx: int, t: float, since: float, still: bool = False) -> Image.Image:
        if not still:
            vid = self._video_frame(idx, since)
            if vid is not None:
                return vid
        art = self.art[idx]
        length = max(0.1, self.t[idx].end - self.t[idx].start)
        if art.bg is None:
            bw, bh = self.gradient_bg.size
            zoom = 1.0 + 0.04 * math.exp(-since * 6)
            cw, ch = int(self.W / zoom), int(self.H / zoom)
            px = (bw - cw) * (0.5 + 0.5 * math.sin(t * 0.18))
            py = (bh - ch) * (0.5 + 0.5 * math.cos(t * 0.13))
            return self.gradient_bg.crop((int(px), int(py), int(px) + cw, int(py) + ch)).resize((self.W, self.H))
        a, b, z0, z1 = art.pan
        k = min(1.0, since / (length + ENTER))
        k = k * k * (3 - 2 * k)  # smoothstep
        zoom = (z0 + (z1 - z0) * k) * (1.0 + 0.06 * math.exp(-since * 7))  # punch on entry
        img = art.bg
        cw, ch = int(self.W / zoom * 1.0), int(self.H / zoom * 1.0)
        cw, ch = min(cw, img.width), min(ch, img.height)
        cx = (img.width - cw) * (a + (b - a) * k)
        cy = (img.height - ch) * 0.35
        return img.crop((int(cx), int(cy), int(cx) + cw, int(cy) + ch)).resize((self.W, self.H), Image.BILINEAR)

    def _content(self, idx: int, since: float) -> Image.Image:
        art = self.art[idx]
        _, _, accent = self.theme
        layer = art.static.copy()
        d = ImageDraw.Draw(layer)
        first = idx == 0
        # Big count-up number
        if art.stat:
            pre, val, suf, dec, commas, x, y, sf = art.stat
            p = 1.0 if first else _ease_out((since - 0.05) / 0.8)
            cur = val * p
            num = f"{cur:,.{dec}f}" if commas else f"{cur:.{dec}f}"
            text = f"{pre}{num}{suf}"
            glow = Image.new("RGBA", layer.size, (0, 0, 0, 0))
            ImageDraw.Draw(glow).text((x, y), text, font=sf, fill=accent + (200,))
            layer.alpha_composite(glow.filter(ImageFilter.GaussianBlur(22)))
            d.text((x, y), text, font=sf, fill=accent + (255,), stroke_width=4, stroke_fill=(0, 0, 0, 255))
        # Headline words slam in
        for k, w in enumerate(art.words):
            p = 1.0 if first else (since - 0.1 - k * WORD_STAGGER) / WORD_IN
            if p <= 0:
                continue
            e = _ease_back(p)
            a = int(255 * min(1.0, p * 1.6))
            dy = int((1 - e) * 70)
            col = accent if w.hot else (255, 255, 255)
            d.text((w.x, w.y + dy), w.text, font=art.font, fill=col + (a,),
                   stroke_width=3, stroke_fill=(0, 0, 0, min(a, 200)))
        # Bouncing emoji when there is no photo
        if art.emoji is not None:
            p = 1.0 if first else (since - 0.05) / 0.35
            if p > 0:
                s = max(0.05, _ease_back(p))
                bob = math.sin(since * 3.2) * 10
                em = art.emoji.resize((max(1, int(art.emoji.width * s)), max(1, int(art.emoji.height * s))))
                em = em.rotate(math.sin(since * 2.1) * 6, expand=True, resample=Image.BICUBIC)
                cx, cy = self.W - SAFE_RIGHT - 130, 335 + bob
                layer.alpha_composite(em, (int(cx - em.width / 2), int(cy - em.height / 2)))
        return layer

    def _place(self, frame: Image.Image, layer: Image.Image, scale: float, dx: int, dy: int) -> None:
        if abs(scale - 1) > 0.002:
            layer = layer.resize((int(self.W * scale), int(self.H * scale)), Image.BILINEAR)
        ox = (self.W - layer.width) // 2 + dx
        oy = (self.H - layer.height) // 2 + dy
        sx, sy = max(0, -ox), max(0, -oy)
        ex, ey = min(layer.width, self.W - ox), min(layer.height, self.H - oy)
        if ex > sx and ey > sy:
            frame.alpha_composite(layer.crop((sx, sy, ex, ey)), (max(0, ox), max(0, oy)))

    def _glitch(self, frame: Image.Image, amount: float) -> Image.Image:
        """RGB split + a few displaced horizontal bands."""
        r, g, b = frame.split()
        off = int(28 * amount)
        r = ImageChops.offset(r, off, 0)
        b = ImageChops.offset(b, -off, 0)
        out = Image.merge("RGB", (r, g, b))
        rnd = random.Random(int(amount * 1000))
        for _ in range(int(6 * amount) + 1):
            y = rnd.randint(0, self.H - 80)
            h = rnd.randint(20, 90)
            band = out.crop((0, y, self.W, y + h))
            out.paste(ImageChops.offset(band, rnd.randint(-80, 80), 0), (0, y))
        return out

    def _progress(self, frame: Image.Image, t: float, idx: int) -> None:
        d = ImageDraw.Draw(frame, "RGBA")
        n = len(self.t)
        gap, x0, x1, y = 12, SAFE_X, self.W - SAFE_X, 150
        seg = (x1 - x0 - gap * (n - 1)) / n
        for i, st in enumerate(self.t):
            sx = x0 + i * (seg + gap)
            d.rounded_rectangle((sx, y, sx + seg, y + 10), radius=5, fill=(255, 255, 255, 80))
            k = 1.0 if i < idx else (0.0 if i > idx else (t - st.start) / max(st.end - st.start, 0.01))
            if k > 0:
                d.rounded_rectangle((sx, y, sx + seg * min(k, 1), y + 10), radius=5, fill=(255, 255, 255, 255))
        _, _, accent = self.theme
        bfont = _font("black", 38)
        # pulsing brand dot
        pulse = 0.6 + 0.4 * math.sin(t * 5)
        d.ellipse((x0, y + 44, x0 + 22, y + 66), fill=accent + (int(255 * pulse),))
        label = f"{self.channel.upper()}  ·  {self.s.category.upper()}"
        d.text((x0 + 36, y + 34), label, font=bfont, fill=(255, 255, 255, 235))
        counter = f"{idx + 1}/{n}"
        d.text((x1 - d.textlength(counter, font=bfont), y + 34), counter, font=bfont, fill=(255, 255, 255, 220))
        credit = self.art[idx].credit
        if credit:
            cf = _font("medium", 24)
            d.text((x0, y + 92), credit[:70], font=cf, fill=(255, 255, 255, 150))

    def _captions(self, frame: Image.Image, t: float, idx: int) -> None:
        words = self.t[idx].words
        if not words or t < words[0].start:
            return
        cur = next((k for k, w in enumerate(words) if w.start <= t < w.end), len(words) - 1)
        chunk_start = (cur // 3) * 3
        chunk = words[chunk_start:chunk_start + 3]
        d = ImageDraw.Draw(frame, "RGBA")
        texts = [w.text.upper() for w in chunk]
        fonts = [self.cap_font_hot if chunk_start + k == cur else self.cap_font for k in range(len(chunk))]
        max_w = self.W - SAFE_X - SAFE_RIGHT
        space = d.textlength(" ", font=self.cap_font)
        lines, line, lw = [], [], 0.0
        for k, tx in enumerate(texts):
            w = d.textlength(tx, font=fonts[k])
            if line and lw + space + w > max_w:
                lines.append(line)
                line, lw = [], 0.0
            lw += (space if line else 0) + w
            line.append(k)
        lines.append(line)
        y = CAPTION_Y
        for ln in lines:
            total = sum(d.textlength(texts[k], font=fonts[k]) for k in ln) + space * (len(ln) - 1)
            x = (self.W - SAFE_RIGHT + SAFE_X - total) / 2
            for k in ln:
                hot = chunk_start + k == cur
                f = fonts[k]
                yy = y - (f.size - self.cap_font.size) // 2
                if hot:
                    tw = d.textlength(texts[k], font=f)
                    d.rounded_rectangle((x - 12, yy - 6, x + tw + 12, yy + f.size + 16), radius=16,
                                        fill=(0, 0, 0, 150))
                d.text((x, yy), texts[k], font=f, fill=CAPTION_YELLOW if hot else (255, 255, 255),
                       stroke_width=9, stroke_fill=(0, 0, 0))
                x += d.textlength(texts[k], font=f) + space
            y += int(self.cap_font.size * 1.2)

    def frame(self, t: float, n: int = 0) -> Image.Image:
        idx = self._slide_at(t)
        since = t - self.t[idx].start

        frame = self._background(idx, t, since).convert("RGBA")
        frame.alpha_composite(self.overlay)

        dx = dy = 0
        if idx == 0 and since < 0.45:
            amp = 16 * (1 - since / 0.45)
            dx, dy = int(self.rng.uniform(-amp, amp)), int(self.rng.uniform(-amp, amp))

        slide_len = self.t[idx].end - self.t[idx].start
        cur = self._content(idx, since)
        if idx > 0 and since < ENTER:
            punch = 1.22 - 0.22 * _ease_back(since / ENTER)
            self._place(frame, cur, punch, 0, 0)
        else:
            drift = 1.0 + 0.03 * (since / max(slide_len, 0.1))
            self._place(frame, cur, drift, dx, dy)

        frame = frame.convert("RGB")
        frame = Image.blend(frame, self.grain[n % len(self.grain)], 0.035)
        if idx > 0 and since < GLITCH:
            frame = self._glitch(frame, 1 - since / GLITCH)
        if idx > 0 and since < 0.1:
            frame = Image.blend(frame, Image.new("RGB", frame.size, (255, 255, 255)), 0.45 * (1 - since / 0.1))
        self._progress(frame, t, idx)
        self._captions(frame, t, idx)
        return frame

    def render(self, audio: Path, out: Path) -> Path:
        out.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{self.W}x{self.H}", "-r", str(self.fps), "-i", "-",
            "-i", str(audio),
            "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-af", "apad", "-t", f"{self.duration:.2f}",
            "-movflags", "+faststart", str(out),
        ]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        total = int(self.duration * self.fps)
        try:
            for n in range(total):
                proc.stdin.write(self.frame(n / self.fps, n).tobytes())
        finally:
            self._close_clip()
        proc.stdin.close()
        if proc.wait() != 0:
            raise RuntimeError("ffmpeg failed")
        return out

    def thumbnail(self, out: Path) -> Path:
        """Cover: the hook photo, huge thumbnail text with the last line in the accent colour."""
        _, _, accent = self.theme
        art = self.art[0]
        img = self._background(0, 0, 10, still=True).convert("RGBA")
        img.alpha_composite(self.overlay)
        d = ImageDraw.Draw(img)
        max_w = self.W - 2 * SAFE_X
        text = self.s.thumbnail_text.upper()
        size = 210
        while size > 90:
            font = _font("black", size)
            lines, cur = [], ""
            for word in text.split():
                trial = f"{cur} {word}".strip()
                if d.textlength(trial, font=font) <= max_w or not cur:
                    cur = trial
                else:
                    lines.append(cur)
                    cur = word
            lines.append(cur)
            if all(d.textlength(l, font=font) <= max_w for l in lines) and len(lines) * size < 900:
                break
            size -= 10
        lh = int(font.size * 1.05)
        y = (self.H - lh * len(lines)) // 2 - 120
        if art.emoji is not None:
            img.alpha_composite(art.emoji.rotate(-8, expand=True), ((self.W - art.emoji.width) // 2, max(220, y - 380)))
        for k, line in enumerate(lines):
            w = d.textlength(line, font=font)
            fill = accent if k == len(lines) - 1 else (255, 255, 255)
            d.text(((self.W - w) / 2, y), line, font=font, fill=fill, stroke_width=14, stroke_fill=(0, 0, 0))
            y += lh
        tag = self.s.category.upper()
        tf = _font("black", 56)
        tw = d.textlength(tag, font=tf)
        d.rounded_rectangle(((self.W - tw) / 2 - 30, y + 60, (self.W + tw) / 2 + 30, y + 150), radius=20, fill=accent)
        d.text(((self.W - tw) / 2, y + 74), tag, font=tf, fill=(10, 10, 20))
        img.convert("RGB").save(out, quality=92)
        return out
