"""Render a Daily Grace Short: painted scenes with slow camera moves and soft
crossfades, floating golden light, a calm serif title, word-by-word captions,
and a closing card with the moral and the verse.
"""
from __future__ import annotations

import glob
import math
import random
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from .voice import SlideTiming

GOLD = (246, 205, 112)
CREAM = (255, 248, 232)
XFADE = 0.7          # seconds of crossfade between scenes
CAPTION_Y = 1290
SAFE_X = 80
SAFE_RIGHT = 140

SERIF_BOLD = ["/usr/share/fonts/opentype/ebgaramond/EBGaramond*SemiBold*.otf",
              "/usr/share/fonts/opentype/ebgaramond/EBGaramond*Bold*.otf",
              "/usr/share/fonts/truetype/crosextra/Caladea-Bold.ttf",
              "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf"]
SERIF_ITALIC = ["/usr/share/fonts/opentype/ebgaramond/EBGaramond12-Italic.otf",
                "/usr/share/fonts/opentype/ebgaramond/EBGaramond*Italic*.otf",
                "/usr/share/fonts/truetype/crosextra/Caladea-Italic.ttf",
                "/usr/share/fonts/truetype/liberation/LiberationSerif-Italic.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Italic.ttf"]
SANS_BOLD = ["/usr/share/fonts/opentype/inter/Inter-Bold.otf",
             "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]


def _font(patterns: list[str], size: int) -> ImageFont.FreeTypeFont:
    for pat in patterns:
        hits = sorted(glob.glob(pat))
        if hits:
            return ImageFont.truetype(hits[0], size)
    return ImageFont.load_default(size)


def _smooth(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def _wrap(d: ImageDraw.ImageDraw, text: str, font, max_w: int) -> list[str]:
    lines, cur = [], ""
    for w in text.split():
        trial = f"{cur} {w}".strip()
        if cur and d.textlength(trial, font=font) > max_w:
            lines.append(cur)
            cur = w
        else:
            cur = trial
    return lines + ([cur] if cur else [])


class GraceRenderer:
    def __init__(self, script, timings: list[SlideTiming], channel: str, width=1080, height=1920, fps=30,
                 paintings=None):
        self.s, self.t, self.channel = script, timings, channel
        self.W, self.H, self.fps = width, height, fps
        self.duration = timings[-1].end + 1.2  # let the verse card breathe
        paintings = paintings or [None] * len(script.scenes)
        self.bgs = [self._prepare(p, i) for i, p in enumerate(paintings)]
        self.overlay = self._overlay()
        self.dot = self._dot()
        rnd = random.Random(7)
        self.motes = [(rnd.uniform(0, width), rnd.uniform(0, height), rnd.uniform(0.4, 1.0),
                       rnd.uniform(14, 40), rnd.uniform(0, 6.28)) for _ in range(38)]
        self.cap_font = _font(SANS_BOLD, 70)
        self.title_font = _font(SERIF_BOLD, 104)
        self.brand_font = _font(SERIF_BOLD, 40)
        self.ref_font = _font(SERIF_BOLD, 46)
        self.title_layer = self._title_layer()
        self.verse_layer = self._verse_layer()

    # ---------- static ----------
    def _fallback(self, i: int) -> Image.Image:
        top, bottom = [(40, 24, 60), (70, 40, 20), (20, 40, 70)][i % 3], (230, 170, 90)
        g = Image.new("RGB", (1, 256))
        for y in range(256):
            k = y / 255
            g.putpixel((0, y), tuple(int(top[c] * (1 - k) + bottom[c] * k) for c in range(3)))
        return g.resize((self.W, self.H))

    def _prepare(self, photo, i: int):
        img = photo.image if photo is not None else self._fallback(i)
        scale = max(self.H * 1.14 / img.height, self.W * 1.14 / img.width)
        img = img.resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS)
        # warm, soft cinematic grade
        img = ImageEnhance.Contrast(img).enhance(1.06)
        img = ImageEnhance.Color(img).enhance(1.08)
        img = Image.blend(img, Image.new("RGB", img.size, (255, 190, 110)), 0.06)
        rnd = random.Random(i * 13 + 5)
        zoom_in = i % 2 == 0
        pan = rnd.choice([(-1, 0), (1, 0), (0, -1), (0, 1)])
        return img, zoom_in, pan

    def _overlay(self) -> Image.Image:
        W, H = self.W, self.H
        a = Image.new("L", (1, H))
        for y in range(H):
            k = y / H
            top = max(0.0, 1 - k / 0.22) ** 1.5 * 150
            bot = max(0.0, (k - 0.58) / 0.42) ** 1.3 * 210
            a.putpixel((0, y), int(min(230, top + bot)))
        a = a.resize((W, H))
        vig = Image.new("L", (W, H), 0)
        ImageDraw.Draw(vig).ellipse((-W * 0.35, -H * 0.12, W * 1.35, H * 1.12), fill=255)
        vig = vig.filter(ImageFilter.GaussianBlur(160))
        from PIL import ImageChops

        a = ImageChops.add(a, Image.eval(vig, lambda v: (255 - v) // 2))
        ov = Image.new("RGBA", (W, H), (12, 6, 2, 0))
        ov.putalpha(a)
        return ov

    def _dot(self) -> Image.Image:
        s = 48
        im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        ImageDraw.Draw(im).ellipse((16, 16, 32, 32), fill=GOLD + (255,))
        return im.filter(ImageFilter.GaussianBlur(5))

    def _title_layer(self) -> Image.Image:
        layer = Image.new("RGBA", (self.W, self.H), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        lines = _wrap(d, self.s.story_title, self.title_font, self.W - 2 * SAFE_X)
        y = 330
        glow = Image.new("RGBA", layer.size, (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow)
        for ln in lines:
            w = d.textlength(ln, font=self.title_font)
            gd.text(((self.W - w) / 2, y), ln, font=self.title_font, fill=(0, 0, 0, 230))
            d.text(((self.W - w) / 2, y), ln, font=self.title_font, fill=CREAM + (255,))
            y += int(self.title_font.size * 1.08)
        ref = self.s.bible_reference.upper()
        w = d.textlength(ref, font=self.ref_font)
        d.line(((self.W - w) / 2 - 70, y + 38, (self.W - w) / 2 - 20, y + 38), fill=GOLD + (255,), width=3)
        d.line(((self.W + w) / 2 + 20, y + 38, (self.W + w) / 2 + 70, y + 38), fill=GOLD + (255,), width=3)
        d.text(((self.W - w) / 2, y + 10), ref, font=self.ref_font, fill=GOLD + (255,))
        shadow = glow.filter(ImageFilter.GaussianBlur(14))
        return Image.alpha_composite(shadow, layer)

    def _verse_layer(self) -> Image.Image:
        layer = Image.new("RGBA", (self.W, self.H), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        max_w = self.W - 2 * SAFE_X - 40
        moral = self.s.moral
        size = 92
        while size > 56:
            mf = _font(SERIF_BOLD, size)
            mlines = _wrap(d, moral, mf, max_w)
            if len(mlines) <= 3:
                break
            size -= 6
        size_v = 54
        while size_v > 36:
            vf = _font(SERIF_ITALIC, size_v)
            vlines = _wrap(d, "“" + self.s.verse_text.strip().strip('"“”') + "”", vf, max_w)
            if len(vlines) <= 6:
                break
            size_v -= 3
        mh = len(mlines) * int(mf.size * 1.1)
        vh = len(vlines) * int(vf.size * 1.25)
        total = mh + 70 + vh + 80
        y = max(300, (1220 - total) // 2 + 120)
        card = Image.new("RGBA", layer.size, (0, 0, 0, 0))
        ImageDraw.Draw(card).rounded_rectangle((SAFE_X - 10, y - 60, self.W - SAFE_X + 10, y + total + 30),
                                               radius=36, fill=(15, 8, 4, 150))
        layer = Image.alpha_composite(layer, card.filter(ImageFilter.GaussianBlur(2)))
        d = ImageDraw.Draw(layer)
        for ln in mlines:
            w = d.textlength(ln, font=mf)
            d.text(((self.W - w) / 2, y), ln, font=mf, fill=GOLD + (255,))
            y += int(mf.size * 1.1)
        y += 25
        d.line((self.W / 2 - 60, y, self.W / 2 + 60, y), fill=GOLD + (200,), width=3)
        y += 45
        for ln in vlines:
            w = d.textlength(ln, font=vf)
            d.text(((self.W - w) / 2, y), ln, font=vf, fill=CREAM + (255,))
            y += int(vf.size * 1.25)
        ref = (getattr(self.s, "verse_reference", "") or self.s.bible_reference)
        w = d.textlength(ref, font=self.ref_font)
        d.text(((self.W - w) / 2, y + 20), ref, font=self.ref_font, fill=GOLD + (255,))
        return layer

    # ---------- per frame ----------
    def _scene_at(self, t: float) -> int:
        for i, st in enumerate(self.t):
            if t < st.end:
                return i
        return len(self.t) - 1

    def _bg(self, i: int, t: float) -> Image.Image:
        img, zoom_in, (px, py) = self.bgs[i]
        start = self.t[i].start - (XFADE if i > 0 else 0)
        end = (self.t[i + 1].start if i + 1 < len(self.t) else self.duration)
        k = max(0.0, min(1.0, (t - start) / max(0.1, end - start + XFADE)))
        z = 1.0 + 0.12 * (k if zoom_in else 1 - k)
        cw, ch = self.W / z, self.H / z
        sx, sy = img.width - cw, img.height - ch
        cx = sx * (0.5 + 0.35 * px * (k - 0.5))
        cy = sy * (0.42 + 0.35 * py * (k - 0.5))
        return img.resize((self.W, self.H), Image.BILINEAR, box=(cx, cy, cx + cw, cy + ch))

    def _motes(self, frame: Image.Image, t: float) -> None:
        for x, y, depth, speed, ph in self.motes:
            yy = (y - t * speed * depth) % (self.H + 60) - 30
            xx = x + math.sin(t * 0.6 + ph) * 30 * depth
            a = 0.35 + 0.35 * math.sin(t * 1.3 + ph * 2)
            s = max(8, int(48 * depth))
            dot = self.dot.resize((s, s)) if s != 48 else self.dot
            if a > 0.05:
                dot = dot.copy()
                dot.putalpha(dot.getchannel("A").point(lambda v, a=a: int(v * a)))
                frame.alpha_composite(dot, (int(xx), int(yy)))

    def _brand(self, frame: Image.Image) -> None:
        d = ImageDraw.Draw(frame)
        text = self.channel.upper()
        spaced = " ".join(text)
        w = d.textlength(spaced, font=self.brand_font)
        x, y = (self.W - w) / 2, 150
        cx = x - 40
        d.line((cx, y + 4, cx, y + 44), fill=GOLD + (230,), width=5)
        d.line((cx - 13, y + 17, cx + 13, y + 17), fill=GOLD + (230,), width=5)
        d.text((x, y), spaced, font=self.brand_font, fill=CREAM + (225,))

    def _captions(self, frame: Image.Image, t: float, idx: int) -> None:
        words = self.t[idx].words
        if not words or t < words[0].start or t > words[-1].end + 0.3:
            return
        cur = next((k for k, w in enumerate(words) if w.start <= t < w.end), len(words) - 1)
        c0 = (cur // 4) * 4
        chunk = words[c0:c0 + 4]
        d = ImageDraw.Draw(frame)
        f = self.cap_font
        texts = [w.text for w in chunk]
        space = d.textlength(" ", font=f)
        max_w = self.W - SAFE_X - SAFE_RIGHT
        lines, line, lw = [], [], 0.0
        for k, tx in enumerate(texts):
            w = d.textlength(tx, font=f)
            if line and lw + space + w > max_w:
                lines.append(line)
                line, lw = [], 0.0
            lw += (space if line else 0) + w
            line.append(k)
        lines.append(line)
        y = CAPTION_Y
        for ln in lines:
            total = sum(d.textlength(texts[k], font=f) for k in ln) + space * (len(ln) - 1)
            x = (self.W - SAFE_RIGHT + SAFE_X - total) / 2
            for k in ln:
                hot = c0 + k == cur
                d.text((x, y), texts[k], font=f, fill=GOLD if hot else (255, 255, 255),
                       stroke_width=7, stroke_fill=(20, 10, 4))
                x += d.textlength(texts[k], font=f) + space
            y += int(f.size * 1.25)

    def _with_alpha(self, layer: Image.Image, a: float) -> Image.Image:
        if a >= 0.999:
            return layer
        out = layer.copy()
        out.putalpha(layer.getchannel("A").point(lambda v: int(v * a)))
        return out

    def frame(self, t: float) -> Image.Image:
        idx = self._scene_at(t)
        frame = self._bg(idx, t)
        if idx > 0 and t < self.t[idx].start + XFADE:
            k = _smooth((t - self.t[idx].start) / XFADE)
            frame = Image.blend(self._bg(idx - 1, t), frame, k)
        frame = frame.convert("RGBA")
        frame.alpha_composite(self.overlay)
        self._motes(frame, t)
        self._brand(frame)
        # Story title over the first scene
        if idx == 0:
            end0 = self.t[0].end
            a = _smooth((t - 0.2) / 0.8) * (1 - _smooth((t - (end0 - 0.6)) / 0.6))
            if a > 0.01:
                frame.alpha_composite(self._with_alpha(self.title_layer, a))
        # Moral + verse over the last scene
        last = len(self.t) - 1
        if idx == last:
            a = _smooth((t - self.t[last].start - 0.3) / 0.9)
            if a > 0.01:
                frame.alpha_composite(self._with_alpha(self.verse_layer, a))
        self._captions(frame, t, idx)
        # fade from and to black
        rgb = frame.convert("RGB")
        fade = min(_smooth(t / 0.5), _smooth((self.duration - t) / 0.8))
        if fade < 0.999:
            rgb = Image.blend(Image.new("RGB", rgb.size, (0, 0, 0)), rgb, fade)
        return rgb

    def render(self, audio: Path, out: Path) -> Path:
        out.parent.mkdir(parents=True, exist_ok=True)
        cmd = ["ffmpeg", "-y", "-loglevel", "error",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{self.W}x{self.H}", "-r", str(self.fps), "-i", "-",
               "-i", str(audio),
               "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-b:a", "192k", "-af", "apad", "-t", f"{self.duration:.2f}",
               "-movflags", "+faststart", str(out)]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        for n in range(int(self.duration * self.fps)):
            proc.stdin.write(self.frame(n / self.fps).tobytes())
        proc.stdin.close()
        if proc.wait() != 0:
            raise RuntimeError("ffmpeg failed")
        return out

    def thumbnail(self, out: Path) -> Path:
        img, _, _ = self.bgs[0]
        x0, y0 = (img.width - self.W) // 2, int((img.height - self.H) * 0.42)
        frame = img.crop((x0, y0, x0 + self.W, y0 + self.H)).convert("RGBA")
        frame.alpha_composite(self.overlay)
        self._brand(frame)
        d = ImageDraw.Draw(frame)
        text = self.s.thumbnail_text.upper()
        size = 170
        while size > 80:
            f = _font(SERIF_BOLD, size)
            lines = _wrap(d, text, f, self.W - 2 * SAFE_X)
            if len(lines) * size < 700 and all(d.textlength(l, font=f) <= self.W - 2 * SAFE_X for l in lines):
                break
            size -= 8
        lh = int(f.size * 1.05)
        y = 1250 - lh * len(lines) // 2
        for k, ln in enumerate(lines):
            w = d.textlength(ln, font=f)
            fill = GOLD if k == len(lines) - 1 else CREAM
            d.text(((self.W - w) / 2, y), ln, font=f, fill=fill, stroke_width=8, stroke_fill=(20, 10, 4))
            y += lh
        ref = self.s.bible_reference.upper()
        w = d.textlength(ref, font=self.ref_font)
        d.text(((self.W - w) / 2, y + 30), ref, font=self.ref_font, fill=GOLD, stroke_width=3, stroke_fill=(20, 10, 4))
        frame.convert("RGB").save(out, quality=92)
        return out
