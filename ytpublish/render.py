"""Render a vertical 9:16 Short: carousel-style slides, word-by-word captions, progress bar.

Frames are drawn with Pillow and piped straight into ffmpeg, so the only
system dependency is ffmpeg itself.
"""
from __future__ import annotations

import math
import random
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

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
}

# Colour themes per category: (top colour, bottom colour, accent)
THEMES = {
    "politics": ((28, 18, 74), (120, 18, 40), (255, 72, 72)),
    "world": ((6, 40, 74), (8, 96, 110), (255, 196, 0)),
    "tech": ((10, 14, 40), (20, 70, 140), (0, 220, 255)),
    "ai": ((24, 6, 52), (70, 20, 140), (180, 255, 60)),
}
CAPTION_YELLOW = (255, 225, 40)
SAFE_X = 70          # left/right margin
SAFE_RIGHT = 150     # Shorts buttons sit on the right
CAPTION_Y = 1340     # caption baseline area, above the Shorts UI at the bottom
SWIPE = 0.32         # seconds for the carousel swipe between slides


def _font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    for name in FONT_CANDIDATES[kind]:
        p = Path(name) if name.startswith("/") else FONT_DIR / name
        if p.exists():
            return ImageFont.truetype(str(p), size)
    return ImageFont.load_default(size)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, max_w: int) -> list[str]:
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if draw.textlength(trial, font=font) <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def _fit(draw, text, kind, max_w, max_h, start, minimum, spacing=1.05):
    size = start
    while size >= minimum:
        font = _font(kind, size)
        lines = _wrap(draw, text, font, max_w)
        h = len(lines) * size * spacing
        if h <= max_h and all(draw.textlength(l, font=font) <= max_w for l in lines):
            return font, lines
        size -= 4
    font = _font(kind, minimum)
    return font, _wrap(draw, text, font, max_w)


def _ease_out(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


class Renderer:
    def __init__(self, script: ShortScript, timings: list[SlideTiming], channel: str,
                 width=1080, height=1920, fps=30):
        self.s, self.t, self.channel = script, timings, channel
        self.W, self.H, self.fps = width, height, fps
        self.theme = THEMES.get(script.category, THEMES["world"])
        self.duration = timings[-1].end + 0.4
        self.bg = self._background()
        self.layers = [self._slide_layer(i) for i in range(len(script.slides))]
        self.cap_font = _font("black", 74)

    # ---------- static layers ----------
    def _background(self) -> Image.Image:
        """A large gradient with soft colour blobs; we pan across it for motion."""
        W, H = int(self.W * 1.25), int(self.H * 1.15)
        top, bottom, accent = self.theme
        grad = Image.new("RGB", (1, H))
        for y in range(H):
            k = y / (H - 1)
            grad.putpixel((0, y), tuple(int(top[c] * (1 - k) + bottom[c] * k) for c in range(3)))
        bg = grad.resize((W, H))
        blobs = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(blobs)
        rnd = random.Random(len(self.s.title))
        for _ in range(6):
            r = rnd.randint(220, 420)
            x, y = rnd.randint(0, W), rnd.randint(0, H)
            col = accent if rnd.random() < 0.4 else (255, 255, 255)
            d.ellipse((x - r, y - r, x + r, y + r), fill=col + (rnd.randint(18, 40),))
        blobs = blobs.filter(ImageFilter.GaussianBlur(120))
        bg = Image.alpha_composite(bg.convert("RGBA"), blobs)
        # Diagonal accent stripes for a "news desk" feel
        stripes = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        sd = ImageDraw.Draw(stripes)
        for i in range(-H, W, 160):
            sd.line((i, 0, i + H, H), fill=(255, 255, 255, 10), width=40)
        return Image.alpha_composite(bg, stripes)

    def _slide_layer(self, i: int) -> Image.Image:
        slide = self.s.slides[i]
        _, _, accent = self.theme
        layer = Image.new("RGBA", (self.W, self.H), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        max_w = self.W - SAFE_X - SAFE_RIGHT

        # Kicker pill
        # Big faded slide number as a background design element
        nfont = _font("black", 420)
        num = f"{i + 1:02d}"
        d.text((self.W - d.textlength(num, font=nfont) + 30, 250), num, font=nfont,
               fill=(255, 255, 255, 0), stroke_width=4, stroke_fill=(255, 255, 255, 38))

        kfont = _font("black", 44)
        ktext = slide.kicker.upper()
        kw = d.textlength(ktext, font=kfont)
        ky = 380
        d.rounded_rectangle((SAFE_X, ky, SAFE_X + kw + 56, ky + 82), radius=18, fill=accent + (255,))
        d.text((SAFE_X + 28, ky + 14), ktext, font=kfont, fill=(10, 10, 20))

        # Headline: bigger on the hook slide
        start = 124 if i == 0 else 108
        hfont, lines = _fit(d, slide.headline, "black", max_w, 520, start, 64)
        y = ky + 130
        lh = int(hfont.size * 1.08)
        for line in lines:
            d.text((SAFE_X + 6, y + 8), line, font=hfont, fill=(0, 0, 0, 120))  # drop shadow
            d.text((SAFE_X, y), line, font=hfont, fill=(255, 255, 255))
            y += lh
        # Accent underline under the headline
        d.rectangle((SAFE_X, y + 24, SAFE_X + 180, y + 38), fill=accent + (255,))

        # Source credit
        sfont = _font("medium", 36)
        credit = "Source: " + ", ".join(self.s.sources[:3])
        d.text((SAFE_X, y + 70), credit, font=sfont, fill=(255, 255, 255, 190))
        return layer

    # ---------- per-frame parts ----------
    def _slide_at(self, t: float) -> int:
        for i, st in enumerate(self.t):
            if t < st.end:
                return i
        return len(self.t) - 1

    def _progress(self, frame: Image.Image, t: float, idx: int) -> None:
        """Instagram-style segmented bar: one segment per slide (the 'carousel')."""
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
        bfont = _font("bold", 38)
        label = f"{self.channel.upper()}  ·  {self.s.category.upper()}"
        d.text((x0, y + 36), label, font=bfont, fill=(255, 255, 255, 220))
        counter = f"{idx + 1}/{n}"
        d.text((x1 - d.textlength(counter, font=bfont), y + 36), counter, font=bfont, fill=(255, 255, 255, 220))

    def _captions(self, frame: Image.Image, t: float, idx: int) -> None:
        words = self.t[idx].words
        if not words:
            return
        cur = next((k for k, w in enumerate(words) if w.start <= t < w.end), None)
        if cur is None:
            if t < words[0].start:
                return
            cur = len(words) - 1
        chunk_start = (cur // 4) * 4
        chunk = words[chunk_start:chunk_start + 4]
        d = ImageDraw.Draw(frame, "RGBA")
        font = self.cap_font
        max_w = self.W - SAFE_X - SAFE_RIGHT
        texts = [w.text.upper() for w in chunk]
        # Two lines max: wrap greedily
        lines, line = [], []
        for k, tx in enumerate(texts):
            trial = " ".join(texts[j] for j in line + [k])
            if line and d.textlength(trial, font=font) > max_w:
                lines.append(line)
                line = [k]
            else:
                line.append(k)
        lines.append(line)
        y = CAPTION_Y
        space = d.textlength(" ", font=font)
        for ln in lines:
            total = sum(d.textlength(texts[k], font=font) for k in ln) + space * (len(ln) - 1)
            x = (self.W - SAFE_RIGHT + SAFE_X - total) / 2
            for k in ln:
                active = chunk_start + k == cur
                fill = CAPTION_YELLOW if active else (255, 255, 255)
                d.text((x, y), texts[k], font=font, fill=fill, stroke_width=8, stroke_fill=(0, 0, 0))
                x += d.textlength(texts[k], font=font) + space
            y += int(font.size * 1.15)

    def frame(self, t: float) -> Image.Image:
        idx = self._slide_at(t)
        # Slow pan across the oversized background
        bw, bh = self.bg.size
        px = (bw - self.W) * (0.5 + 0.5 * math.sin(t * 0.15))
        py = (bh - self.H) * (0.5 + 0.5 * math.cos(t * 0.11))
        frame = self.bg.crop((int(px), int(py), int(px) + self.W, int(py) + self.H)).copy()

        since = t - self.t[idx].start
        if idx == 0 and since < 0.3:
            # Hook slide "pops" in; frame 0 is already readable for the preview frame.
            scale = 1.06 - 0.06 * _ease_out(since / 0.3)
            layer = self.layers[0]
            w, h = int(self.W * scale), int(self.H * scale)
            big = layer.resize((w, h))
            ox, oy = (w - self.W) // 2, (h - self.H) // 2
            frame.alpha_composite(big.crop((ox, oy, ox + self.W, oy + self.H)), (0, 0))
        elif idx > 0 and since < SWIPE:
            k = _ease_out(since / SWIPE)
            off = int(self.W * k)
            # Carousel swipe: previous slide slides out left, next slides in from right.
            # alpha_composite needs non-negative dest, so crop instead of offsetting left.
            if off < self.W:
                prev = self.layers[idx - 1].crop((off, 0, self.W, self.H))
                frame.alpha_composite(prev, (0, 0))
            if off > 0:
                nxt = self.layers[idx].crop((0, 0, off, self.H))
                frame.alpha_composite(nxt, (self.W - off, 0))
        else:
            frame.alpha_composite(self.layers[idx])

        # Drawing translucent shapes blends only on an RGB image.
        frame = frame.convert("RGB")
        self._progress(frame, t, idx)
        self._captions(frame, t, idx)
        return frame

    def render(self, audio: Path, out: Path) -> Path:
        out.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{self.W}x{self.H}", "-r", str(self.fps), "-i", "-",
            "-i", str(audio),
            "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "160k", "-af", "apad", "-t", f"{self.duration:.2f}", "-movflags", "+faststart", str(out),
        ]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        total = int(self.duration * self.fps)
        for n in range(total):
            proc.stdin.write(self.frame(n / self.fps).tobytes())
        proc.stdin.close()
        if proc.wait() != 0:
            raise RuntimeError("ffmpeg failed")
        return out

    def thumbnail(self, out: Path) -> Path:
        """Cover image: hook slide background with the big thumbnail text."""
        _, _, accent = self.theme
        img = self.bg.crop((0, 0, self.W, self.H)).copy()
        d = ImageDraw.Draw(img)
        max_w = self.W - 2 * SAFE_X
        font, lines = _fit(d, self.s.thumbnail_text.upper(), "black", max_w, 900, 190, 90)
        lh = int(font.size * 1.05)
        y = (self.H - lh * len(lines)) // 2 - 100
        for k, line in enumerate(lines):
            w = d.textlength(line, font=font)
            fill = accent if k == len(lines) - 1 else (255, 255, 255)
            d.text(((self.W - w) / 2, y), line, font=font, fill=fill, stroke_width=10, stroke_fill=(0, 0, 0))
            y += lh
        tag = self.s.category.upper()
        tf = _font("black", 56)
        tw = d.textlength(tag, font=tf)
        d.rounded_rectangle(((self.W - tw) / 2 - 30, y + 60, (self.W + tw) / 2 + 30, y + 150), radius=20, fill=accent)
        d.text(((self.W - tw) / 2, y + 74), tag, font=tf, fill=(10, 10, 20))
        img.convert("RGB").save(out, quality=92)
        return out
