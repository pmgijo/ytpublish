"""Render a vertical 9:16 Short.

Style: carousel slides that punch in, words that pop onto the screen one by
one with key words coloured, a big bouncing emoji per slide, camera shake and
a flash on the hook, slow zoom while a slide is up, karaoke captions and a
story-style progress bar.

Frames are drawn with Pillow and piped straight into ffmpeg.
"""
from __future__ import annotations

import math
import random
import subprocess
from dataclasses import dataclass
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
EMOJI_FONT = "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf"

# Colour themes per category: (top colour, bottom colour, accent)
THEMES = {
    "politics": ((28, 18, 74), (120, 18, 40), (255, 72, 72)),
    "world": ((6, 40, 74), (8, 96, 110), (255, 196, 0)),
    "tech": ((10, 14, 40), (20, 70, 140), (0, 220, 255)),
    "ai": ((24, 6, 52), (70, 20, 140), (180, 255, 60)),
}
CAPTION_YELLOW = (255, 225, 40)
SAFE_X = 70          # left margin
SAFE_RIGHT = 150     # Shorts buttons sit on the right
CAPTION_Y = 1340     # captions sit above the Shorts UI at the bottom
ENTER = 0.28         # seconds for a slide to punch in
WORD_STAGGER = 0.07  # seconds between headline words appearing
WORD_IN = 0.14       # seconds for one word to pop in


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
    """Overshoots a little then settles: the 'punch' feel."""
    x = max(0.0, min(1.0, x))
    c1, c3 = 1.9, 2.9
    return 1 + c3 * (x - 1) ** 3 + c1 * (x - 1) ** 2


def _emoji(char: str, size: int) -> Image.Image | None:
    if not char or not Path(EMOJI_FONT).exists():
        return None
    try:
        f = ImageFont.truetype(EMOJI_FONT, 109)  # the only size this bitmap font has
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


@dataclass
class WordBox:
    text: str
    x: int
    y: int
    hot: bool  # emphasised word, drawn in the accent colour


@dataclass
class SlideArt:
    static: Image.Image      # kicker, number, underline, source
    words: list[WordBox]
    font: ImageFont.FreeTypeFont
    emoji: Image.Image | None


class Renderer:
    def __init__(self, script: ShortScript, timings: list[SlideTiming], channel: str,
                 width=1080, height=1920, fps=30):
        self.s, self.t, self.channel = script, timings, channel
        self.W, self.H, self.fps = width, height, fps
        self.theme = THEMES.get(script.category, THEMES["world"])
        self.duration = timings[-1].end + 0.5
        self.bg = self._background()
        self.art = [self._slide_art(i) for i in range(len(script.slides))]
        self.cap_font = _font("black", 74)
        self.cap_font_hot = _font("black", 86)
        self.rng = random.Random(1)

    # ---------- static parts ----------
    def _background(self) -> Image.Image:
        """A large gradient with soft colour blobs; we pan and zoom across it."""
        W, H = int(self.W * 1.3), int(self.H * 1.2)
        top, bottom, accent = self.theme
        grad = Image.new("RGB", (1, H))
        for y in range(H):
            k = y / (H - 1)
            grad.putpixel((0, y), tuple(int(top[c] * (1 - k) + bottom[c] * k) for c in range(3)))
        bg = grad.resize((W, H))
        blobs = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(blobs)
        rnd = random.Random(len(self.s.title))
        for _ in range(7):
            r = rnd.randint(220, 460)
            x, y = rnd.randint(0, W), rnd.randint(0, H)
            col = accent if rnd.random() < 0.45 else (255, 255, 255)
            d.ellipse((x - r, y - r, x + r, y + r), fill=col + (rnd.randint(22, 48),))
        blobs = blobs.filter(ImageFilter.GaussianBlur(120))
        bg = Image.alpha_composite(bg.convert("RGBA"), blobs)
        stripes = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        sd = ImageDraw.Draw(stripes)
        for i in range(-H, W, 160):
            sd.line((i, 0, i + H, H), fill=(255, 255, 255, 10), width=40)
        # Vignette pulls the eye to the centre
        vig = Image.new("L", (W, H), 0)
        ImageDraw.Draw(vig).ellipse((-W * 0.25, -H * 0.1, W * 1.25, H * 1.1), fill=255)
        vig = vig.filter(ImageFilter.GaussianBlur(200))
        dark = Image.new("RGBA", (W, H), (0, 0, 0, 150))
        dark.putalpha(Image.eval(vig, lambda v: 150 - v * 150 // 255))
        return Image.alpha_composite(Image.alpha_composite(bg, stripes), dark).convert("RGB")

    def _slide_art(self, i: int) -> SlideArt:
        slide = self.s.slides[i]
        _, _, accent = self.theme
        layer = Image.new("RGBA", (self.W, self.H), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        max_w = self.W - SAFE_X - SAFE_RIGHT

        # Big faded slide number as a design element
        nfont = _font("black", 420)
        num = f"{i + 1:02d}"
        d.text((self.W - d.textlength(num, font=nfont) + 30, 230), num, font=nfont,
               fill=(255, 255, 255, 0), stroke_width=4, stroke_fill=(255, 255, 255, 36))

        # Kicker pill
        kfont = _font("black", 46)
        ktext = slide.kicker.upper()
        kw = d.textlength(ktext, font=kfont)
        ky = 440
        d.rounded_rectangle((SAFE_X, ky, SAFE_X + kw + 56, ky + 84), radius=18, fill=accent + (255,))
        d.text((SAFE_X + 28, ky + 14), ktext, font=kfont, fill=(10, 10, 20))

        # Headline layout, word by word, with *emphasis* markers
        # *emphasis* can span several words
        inside = False
        fixed = []
        for raw in slide.headline.split():
            starts, ends = raw.startswith("*"), raw.rstrip(",.?!:;").endswith("*")
            hot = inside or starts
            if starts:
                inside = True
            if ends:
                inside = False
            fixed.append((raw.replace("*", ""), hot or ends))
        tokens = fixed

        size = 128 if i == 0 else 112
        while True:
            font = _font("black", size)
            space = d.textlength(" ", font=font)
            lh = int(size * 1.1)
            words, x, y = [], SAFE_X, ky + 130
            for text, hot in tokens:
                w = d.textlength(text, font=font)
                if x > SAFE_X and x + w > SAFE_X + max_w:
                    x, y = SAFE_X, y + lh
                words.append(WordBox(text, int(x), int(y), hot))
                x += w + space
            bottom = y + lh
            if (bottom - (ky + 130) <= 500 and all(d.textlength(t, font=font) <= max_w for t, _ in tokens)) or size <= 64:
                break
            size -= 6

        d.rectangle((SAFE_X, bottom + 22, SAFE_X + 180, bottom + 36), fill=accent + (255,))
        sfont = _font("medium", 36)
        credit = "Source: " + ", ".join(self.s.sources[:3])
        d.text((SAFE_X, bottom + 66), credit, font=sfont, fill=(255, 255, 255, 190))
        return SlideArt(layer, words, font, _emoji(slide.emoji, 230))

    # ---------- per-frame parts ----------
    def _slide_at(self, t: float) -> int:
        for i, st in enumerate(self.t):
            if t < st.end:
                return i
        return len(self.t) - 1

    def _content(self, idx: int, since: float) -> Image.Image:
        """The slide's foreground at `since` seconds into the slide."""
        art = self.art[idx]
        _, _, accent = self.theme
        layer = art.static.copy()
        d = ImageDraw.Draw(layer)
        for k, w in enumerate(art.words):
            # The hook slide is fully visible from frame 0 (it doubles as the preview frame)
            p = 1.0 if idx == 0 else (since - 0.08 - k * WORD_STAGGER) / WORD_IN
            if p <= 0:
                continue
            e = _ease_back(p)
            a = int(255 * min(1.0, p * 1.5))
            dy = int((1 - e) * 60)
            col = accent if w.hot else (255, 255, 255)
            d.text((w.x + 6, w.y + dy + 8), w.text, font=art.font, fill=(0, 0, 0, min(a, 130)))
            d.text((w.x, w.y + dy), w.text, font=art.font, fill=col + (a,))
        if art.emoji is not None:
            p = 1.0 if idx == 0 else (since - 0.05) / 0.35
            if p > 0:
                s = max(0.05, _ease_back(p))
                bob = math.sin(since * 3.2) * 10
                em = art.emoji.resize((max(1, int(art.emoji.width * s)), max(1, int(art.emoji.height * s))))
                cx, cy = self.W - SAFE_RIGHT - 130, 335 + bob
                rot = math.sin(since * 2.1) * 6
                em = em.rotate(rot, expand=True, resample=Image.BICUBIC)
                layer.alpha_composite(em, (int(cx - em.width / 2), int(cy - em.height / 2)))
        return layer

    def _place(self, frame: Image.Image, layer: Image.Image, scale: float, dx: int, dy: int) -> None:
        """Composite `layer` onto `frame`, scaled around the centre and offset."""
        if abs(scale - 1) > 0.002:
            w, h = int(self.W * scale), int(self.H * scale)
            layer = layer.resize((w, h), Image.BILINEAR)
        ox = (self.W - layer.width) // 2 + dx
        oy = (self.H - layer.height) // 2 + dy
        # crop to the visible part (alpha_composite needs a non-negative dest)
        sx, sy = max(0, -ox), max(0, -oy)
        ex, ey = min(layer.width, self.W - ox), min(layer.height, self.H - oy)
        if ex <= sx or ey <= sy:
            return
        frame.alpha_composite(layer.crop((sx, sy, ex, ey)), (max(0, ox), max(0, oy)))

    def _progress(self, frame: Image.Image, t: float, idx: int) -> None:
        """Story-style segmented bar: one segment per slide (the 'carousel')."""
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
                    pad = 10
                    tw = d.textlength(texts[k], font=f)
                    d.rounded_rectangle((x - pad, yy - 4, x + tw + pad, yy + f.size + 14), radius=14,
                                        fill=(0, 0, 0, 120))
                d.text((x, yy), texts[k], font=f, fill=CAPTION_YELLOW if hot else (255, 255, 255),
                       stroke_width=8, stroke_fill=(0, 0, 0))
                x += d.textlength(texts[k], font=f) + space
            y += int(self.cap_font.size * 1.2)

    def frame(self, t: float) -> Image.Image:
        idx = self._slide_at(t)
        since = t - self.t[idx].start
        slide_len = self.t[idx].end - self.t[idx].start

        # Background: slow pan plus a gentle zoom pulse on every slide change
        bw, bh = self.bg.size
        zoom = 1.0 + 0.04 * math.exp(-since * 6)
        cw, ch = int(self.W / zoom), int(self.H / zoom)
        px = (bw - cw) * (0.5 + 0.5 * math.sin(t * 0.18))
        py = (bh - ch) * (0.5 + 0.5 * math.cos(t * 0.13))
        frame = self.bg.crop((int(px), int(py), int(px) + cw, int(py) + ch)).resize((self.W, self.H))
        frame = frame.convert("RGBA")

        # Camera shake on the hook
        shake = 0
        if idx == 0 and since < 0.45:
            amp = 18 * (1 - since / 0.45)
            shake = (int(self.rng.uniform(-amp, amp)), int(self.rng.uniform(-amp, amp)))
        dx, dy = shake if shake else (0, 0)

        # Slow push-in while the slide is up
        drift = 1.0 + 0.035 * (since / max(slide_len, 0.1))
        cur = self._content(idx, since)
        if since < ENTER and idx > 0:
            # Previous slide flies out left, new one punches in from the right
            k = _ease_out(since / ENTER)
            prev_len = self.t[idx - 1].end - self.t[idx - 1].start
            prev = self._content(idx - 1, prev_len)
            self._place(frame, prev, 1.035 - 0.1 * k, int(-self.W * 0.9 * k), 0)
            punch = 1.18 - 0.18 * _ease_back(since / ENTER)
            self._place(frame, cur, punch, int(self.W * 0.6 * (1 - k)), 0)
        elif idx == 0 and since < ENTER:
            punch = 1.06 - 0.06 * _ease_back(since / ENTER)
            self._place(frame, cur, punch, dx, dy)
        else:
            self._place(frame, cur, drift, dx, dy)

        frame = frame.convert("RGB")
        # White flash on every cut
        if since < 0.12 and idx > 0:  # no flash on frame 0: it is the preview frame
            a = int(110 * (1 - since / 0.12))
            frame = Image.blend(frame, Image.new("RGB", frame.size, (255, 255, 255)), a / 255)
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
            "-c:a", "aac", "-b:a", "192k", "-af", "apad", "-t", f"{self.duration:.2f}",
            "-movflags", "+faststart", str(out),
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
        """Cover image: big thumbnail text, emoji, category tag."""
        _, _, accent = self.theme
        bw, bh = self.bg.size
        img = self.bg.crop(((bw - self.W) // 2, (bh - self.H) // 2,
                            (bw + self.W) // 2, (bh + self.H) // 2)).convert("RGBA")
        d = ImageDraw.Draw(img)
        max_w = self.W - 2 * SAFE_X
        text = self.s.thumbnail_text.upper()
        size = 200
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
        y = (self.H - lh * len(lines)) // 2 - 60
        em = _emoji(self.s.slides[0].emoji, 300)
        if em is not None:
            img.alpha_composite(em.rotate(-8, expand=True), ((self.W - em.width) // 2, max(220, y - 380)))
        for k, line in enumerate(lines):
            w = d.textlength(line, font=font)
            fill = accent if k == len(lines) - 1 else (255, 255, 255)
            d.text(((self.W - w) / 2, y), line, font=font, fill=fill, stroke_width=12, stroke_fill=(0, 0, 0))
            y += lh
        tag = self.s.category.upper()
        tf = _font("black", 56)
        tw = d.textlength(tag, font=tf)
        d.rounded_rectangle(((self.W - tw) / 2 - 30, y + 60, (self.W + tw) / 2 + 30, y + 150), radius=20, fill=accent)
        d.text(((self.W - tw) / 2, y + 74), tag, font=tf, fill=(10, 10, 20))
        img.convert("RGB").save(out, quality=92)
        return out
