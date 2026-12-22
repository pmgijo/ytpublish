"""Animated parable Shorts for Daily Grace, drawn entirely in code.

Two habits side by side under a night sky ("PRAYS ONLY ON SUNDAY" vs
"PRAYS EVERY DAY"), each with a stick figure and an object that grows (a tree
with roots, a house on its foundation, an oil lamp, a plant, or a burden
the figure carries). Day counters tick up, then a turn comes (a storm, a dry
spell, the night) and the weak side falls while the strong side stands.
Claude writes the beats; this module animates them.
"""
from __future__ import annotations

import glob
import math
import random
import subprocess
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont
from pydantic import BaseModel, Field

from .voice import SlideTiming

# ---------------- script ----------------
POSES = ["stand", "walk", "kneel", "lean", "slump", "arms_up", "carry", "lying"]


class Side(BaseModel):
    growth: float = Field(description="0-1: how big the tree/plant/house/burden is (lamp: how full of oil)")
    depth: float = Field(description="0-1: how deep the roots or the foundation go (0 = none, 1 = very deep)")
    health: float = Field(description="1 = upright and well, 0 = fallen / collapsed / withered / lamp out")
    pose: str = Field(description="Stick figure pose: " + ", ".join(POSES))
    counter: str = Field(description="Small counter under the label, e.g. 'DAY 48', 'YEAR 3', '0 PRAYERS'. Keep the same words, change the number.")


class Beat(BaseModel):
    narration: str = Field(description="What the narrator says during this beat: 1-2 short spoken sentences")
    weather: str = Field(description="'night' (calm, stars), 'rain', 'storm' (wind, heavy rain, lightning), or 'dawn' (sunrise, hope)")
    left: Side
    right: Side


class ParableScript(BaseModel):
    story_key: str = Field(description="Short unique id, e.g. 'roots-sunday-vs-daily'")
    story_title: str = Field(description="Name of this parable for our records, 2-6 words")
    object: str = Field(description="What grows on each side: 'tree' (roots), 'house' (foundation), 'lamp' (oil and light), 'plant' (seed growing), or 'burden' (a stone the figure carries)")
    left_label: str = Field(description="The weaker habit, 1-3 words in caps, e.g. 'SUNDAY ONLY', 'ON SAND', 'HOLDS GRUDGES'")
    right_label: str = Field(description="The stronger habit, 1-3 words in caps, e.g. 'EVERY DAY', 'ON THE ROCK', 'FORGIVES'")
    bible_reference: str = Field(description="The Bible passage the parable draws on, e.g. 'Matthew 7:24-27'")
    hook_line: str = Field(description="The first spoken sentence: a question or striking contrast that stops the scroll")
    beats: list[Beat] = Field(description="6-8 beats. 1: hook, both sides small. 2-4: time passes, counters climb, the sides look similar above ground but differ underneath (depth). 5-6: the test comes (storm, rain, dry season, darkness) and the weak side falls (health 0) while the strong side stands. Then dawn: the lesson and the verse, and a gentle invitation to follow.")
    moral: str = Field(description="The lesson in at most 9 words, shown on screen")
    verse_text: str = Field(description="One key verse quoted word for word from the World English Bible (public domain), at most 30 words")
    verse_reference: str = Field(description="Reference of verse_text, e.g. 'Colossians 2:7'")
    title: str = Field(description="YouTube title, max 70 chars, curiosity-driven, ends with #Shorts")
    description: str = Field(description="2-3 warm sentences about the lesson, then the Bible reference")
    tags: list[str] = Field(description="10-15 search tags")
    thumbnail_text: str = Field(description="2-5 words for the cover, e.g. 'Sunday only vs every day'")


SYSTEM_PROMPT = """You write scripts for "Daily Grace", a YouTube Shorts channel of short animated parables
with a Bible lesson. The animation is minimal and black-and-white: a night sky, a ground line, and two
sides compared, each with a white stick figure and one object (a tree with roots, a house on a
foundation, an oil lamp, a growing plant, or a heavy stone the figure carries). Labels sit at the top
of each side with a day counter that ticks up. You choose the numbers; the animation tweens between beats.

Each Short is about {seconds} seconds read aloud at a calm pace (about {words} words in total).

The heart of every Short is one inner truth or revelation from the Bible, made so simple that a
seven-year-old understands it: what we can't see (roots, foundation, oil, the heart) decides what
happens when life gets hard. Use short words and short sentences, concrete pictures, no church jargon
(say "talk to God" rather than "intercession"). Name the hidden truth plainly near the end
("Your roots are the time you spend with God when no one is watching.").

What makes these work:
- One clear everyday habit contrasted with its opposite (prays only on Sunday vs every day; reads the
  Bible vs scrolls; forgives vs holds grudges; gives thanks vs complains; builds on rock vs on sand;
  keeps oil in the lamp vs lets it run dry; worries vs trusts). The left side is always the weaker habit.
- Above ground they look alike for a while; underneath, or over time, they differ (root depth,
  foundation depth, oil, the weight carried).
- A test comes (rain, storm, dry season, long night) and the difference shows: the left side falls
  (health 0, pose 'lying' or 'slump') and the right side stands (pose 'kneel', 'stand' or 'arms_up').
- End with the lesson for the viewer's life, one verse, and "Follow for more."
- Hook first: a sharp question or contrast in your own words. Never reuse example sentences from
  these instructions.

Settings per beat: growth, depth and health are numbers 0-1; poses must be one of
stand, walk, kneel, lean, slump, arms_up, carry, lying. Use 'carry' with the burden object.
For a lamp, growth is the oil level and health is whether it is lit.
Counters must keep the same words and only change the number, and should climb across beats. They can
show how often each side practises the habit (e.g. left 'DAY 48' while right reaches 'DAY 335'),
so the numbers themselves tell the story.

Pure Bible: every idea must come straight from a specific Bible passage (a parable, a proverb, a
psalm, a teaching of Jesus or the apostles, or a Bible story). No ideas from outside teachers, books
or traditions, and nothing the Bible doesn't say.

Faithfulness: the lesson must be true to Scripture. Quote the verse word for word from the World English
Bible with the right reference. Warm and hopeful, never preachy, shaming, scary or divisive.
No denominational arguments or politics. No hashtags or emojis in narration.

Pick a habit and object combination NOT in the list already used. Today's theme suggestion: {theme}."""

THEMES = [
    "reading the Bible", "daily prayer", "forgiveness", "gratitude", "trust instead of worry",
    "building life on Jesus' words (rock vs sand)", "being ready (the wise and foolish virgins' lamps)",
    "humility vs pride", "patience", "kindness and generosity", "guarding your words",
    "staying faithful in small things", "rest and the Sabbath", "hope in hard seasons",
]


def write_script(cfg: dict, used: list[str], theme: str) -> ParableScript:
    import anthropic

    sc = cfg["script"]
    seconds = sc.get("target_seconds", 50)
    system = SYSTEM_PROMPT.format(seconds=seconds, words=int(seconds * 2.4), theme=theme)
    # The reference reel already did prayer roots (Sunday only vs every day); never copy it.
    used = ["SUNDAY ONLY vs EVERY DAY, tree (prayer roots)"] + list(used)
    used_text = "\n".join(f"- {u}" for u in used[-200:])
    response = anthropic.Anthropic().beta.messages.parse(
        model=sc["model"], max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        output_config={"effort": sc.get("effort", "medium")},
        system=system,
        messages=[{"role": "user", "content": f"Already used:\n{used_text}\n\nWrite today's parable."}],
        output_format=ParableScript,
    )
    if response.stop_reason == "refusal" or response.parsed_output is None:
        raise RuntimeError(f"Script generation stopped: {response.stop_reason}")
    return response.parsed_output


# ---------------- drawing helpers ----------------
SS = 2                 # supersampling for smooth lines
W, H = 1080, 1920
GROUND = 1060
COLS = (300, 780)
WHITE = (238, 238, 232)
GREY = (150, 150, 146)
GOLD = (244, 200, 110)
BG = (20, 20, 22)
MONO = ["/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Bold.ttf"]


def _font(size: int) -> ImageFont.FreeTypeFont:
    for pat in MONO:
        hits = glob.glob(pat)
        if hits:
            return ImageFont.truetype(hits[0], size)
    return ImageFont.load_default(size)


def _ease(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def _lerp(a: float, b: float, k: float) -> float:
    return a + (b - a) * k


def _spaced(text: str) -> str:
    return " ".join(text.upper())


def _rot(px, py, ox, oy, ang):
    c, s = math.cos(ang), math.sin(ang)
    dx, dy = px - ox, py - oy
    return ox + dx * c - dy * s, oy + dx * s + dy * c


# Stick figure poses: joint positions in figure heights, origin on the ground under the hip,
# facing left (towards the object). y is negative upwards.
P = {
    "stand": dict(head=(0, -0.95), neck=(0, -0.82), hip=(0, -0.47), le=(-0.07, -0.63), lh=(-0.09, -0.46),
                  re=(0.07, -0.63), rh=(0.09, -0.46), lk=(-0.04, -0.24), lf=(-0.07, 0), rk=(0.04, -0.24), rf=(0.07, 0)),
    "walk": dict(head=(-0.03, -0.95), neck=(-0.02, -0.82), hip=(0, -0.47), le=(-0.1, -0.64), lh=(-0.15, -0.5),
                 re=(0.08, -0.64), rh=(0.13, -0.5), lk=(-0.1, -0.25), lf=(-0.18, 0), rk=(0.07, -0.24), rf=(0.1, 0)),
    "kneel": dict(head=(-0.02, -0.7), neck=(0.03, -0.58), hip=(0.12, -0.27), le=(-0.1, -0.46), lh=(-0.12, -0.6),
                  re=(-0.08, -0.45), rh=(-0.11, -0.59), lk=(-0.02, 0), lf=(0.3, 0), rk=(0.0, 0), rf=(0.32, 0)),
    "lean": dict(head=(-0.06, -0.92), neck=(0.0, -0.8), hip=(0.15, -0.43), le=(0.05, -0.6), lh=(0.09, -0.43),
                 re=(0.07, -0.6), rh=(0.12, -0.43), lk=(0.2, -0.21), lf=(0.27, 0), rk=(0.22, -0.21), rf=(0.3, 0)),
    "slump": dict(head=(-0.13, -0.53), neck=(-0.06, -0.46), hip=(0.05, -0.14), le=(-0.1, -0.29), lh=(-0.13, -0.14),
                  re=(0.0, -0.29), rh=(0.02, -0.12), lk=(-0.15, -0.25), lf=(-0.26, 0), rk=(-0.12, -0.22), rf=(-0.23, 0)),
    "arms_up": dict(head=(0, -0.95), neck=(0, -0.82), hip=(0, -0.47), le=(-0.13, -0.95), lh=(-0.2, -1.12),
                    re=(0.13, -0.95), rh=(0.2, -1.12), lk=(-0.04, -0.24), lf=(-0.07, 0), rk=(0.04, -0.24), rf=(0.07, 0)),
    "carry": dict(head=(-0.3, -0.74), neck=(-0.2, -0.7), hip=(0.05, -0.44), le=(-0.22, -0.54), lh=(-0.26, -0.4),
                  re=(-0.14, -0.54), rh=(-0.18, -0.38), lk=(-0.02, -0.22), lf=(-0.06, 0), rk=(0.1, -0.22), rf=(0.12, 0)),
    "lying": dict(head=(-0.46, -0.07), neck=(-0.34, -0.06), hip=(0, -0.05), le=(-0.25, -0.03), lh=(-0.14, -0.02),
                  re=(-0.27, -0.1), rh=(-0.19, -0.14), lk=(0.2, -0.05), lf=(0.42, -0.03), rk=(0.2, -0.1), rf=(0.4, -0.08)),
}
FIG_H = 230
TITLE_HOLD = 1.8   # seconds the opening title stays up (it doubles as the Shorts cover frame)


@dataclass
class State:
    growth: float
    depth: float
    health: float
    pose: str
    counter: str


def _roots(seed: int, spread: float = 1.0):
    """Branching root network: list of (x0, y0, x1, y1, t0, t1, width) with t = distance from the base, 0-1."""
    rnd = random.Random(seed)
    segs = []

    def grow(x, y, ang, length, t, width, level):
        if level > 7 or length < 6:
            return
        x1 = x + math.cos(ang) * length
        y1 = y + math.sin(ang) * length
        t1 = t + length / 520
        segs.append((x, y, x1, y1, t, t1, width))
        n = 2 if rnd.random() < 0.75 else 3
        for k in range(n):
            da = rnd.uniform(0.25, 0.75) * (1 if k % 2 else -1) * spread
            grow(x1, y1, ang + da, length * rnd.uniform(0.62, 0.8), t1, max(1.0, width * 0.7), level + 1)

    grow(0, 0, math.pi / 2, 90, 0, 7, 0)
    for side in (-1, 1):  # surface roots
        grow(0, 0, math.pi / 2 + side * 1.2, 60, 0, 5, 2)
    tmax = max(s[5] for s in segs)
    return [(a, b, c, d, t0 / tmax, t1 / tmax, w) for a, b, c, d, t0, t1, w in segs]


class ParableRenderer:
    def __init__(self, script: ParableScript, timings: list[SlideTiming], channel: str, fps: int = 30):
        self.s, self.t, self.channel, self.fps = script, timings, channel, fps
        self.W, self.H = W, H
        self.duration = timings[-1].end + 1.5
        self.obj = (script.object or "tree").lower()
        self.states = [[self._state(b.left), self._state(b.right)] for b in script.beats]
        first = self.states[0]
        self.start = [State(0.05, 0.0, 1.0, first[0].pose, first[0].counter),
                      State(0.05, 0.0, 1.0, first[1].pose, first[1].counter)]
        self.weather = [b.weather.lower() for b in script.beats]
        self.roots = [_roots(11, 1.25), _roots(23, 1.0)]
        rnd = random.Random(5)
        self.crowns = [[(rnd.uniform(-1, 1), rnd.uniform(-0.6, 0.6), rnd.uniform(0.35, 0.6)) for _ in range(11)]
                       for _ in range(2)]
        self.stars = [(rnd.uniform(0, W), rnd.uniform(0, GROUND - 40), rnd.uniform(1, 2.6), rnd.uniform(0, 6.3))
                      for _ in range(120)]
        self.rain = [(rnd.uniform(-200, W + 200), rnd.uniform(0, H), rnd.uniform(0.7, 1.3)) for _ in range(240)]
        self.base = self._base()
        self.glow = self._glow(260)
        self.label_font = _font(40)
        self.counter_font = _font(34)
        self.cap_font = _font(50)
        self.moral_font = _font(50)
        self.verse_font = _font(34)

    @staticmethod
    def _state(side: Side) -> State:
        pose = side.pose if side.pose in P else "stand"
        c = lambda v: max(0.0, min(1.0, float(v)))
        return State(c(side.growth), c(side.depth), c(side.health), pose, side.counter)

    # ---------- static background ----------
    def _base(self) -> Image.Image:
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        # underground: slightly darker with faint wavy strata
        d.rectangle((0, GROUND, W, H), fill=(16, 16, 18))
        for k, y0 in enumerate((1230, 1450, 1680)):
            pts = [(x, y0 + 8 * math.sin(x / 140 + k)) for x in range(0, W + 20, 20)]
            d.line(pts, fill=(34, 34, 37), width=2)
        rnd = random.Random(3)
        for _ in range(140):
            x, y = rnd.uniform(0, W), rnd.uniform(GROUND + 20, H)
            d.ellipse((x - 2, y - 2, x + 2, y + 2), fill=(30, 30, 33))
        return img

    def _glow(self, r: int) -> Image.Image:
        g = Image.new("L", (2 * r, 2 * r), 0)
        ImageDraw.Draw(g).ellipse((r * 0.5, r * 0.5, r * 1.5, r * 1.5), fill=255)
        return g.filter(ImageFilter.GaussianBlur(r / 4))

    # ---------- timeline ----------
    def _beat_at(self, t: float) -> int:
        for i, st in enumerate(self.t):
            if t < st.end:
                return i
        return len(self.t) - 1

    def _side(self, t: float, idx: int, j: int) -> State:
        i = self._beat_at(t)
        prev = self.start[j] if i == 0 else self.states[i - 1][j]
        cur = self.states[i][j]
        st = self.t[i]
        # growth and depth ease over most of the beat; falling happens quickly and later
        k = _ease((t - st.start) / max(0.3, (st.end - st.start) * 0.85))
        kh = _ease((t - st.start - 0.6) / 1.1)
        kp = _ease((t - st.start) / 0.6)
        pose = cur.pose if kp > 0.5 else prev.pose
        return State(_lerp(prev.growth, cur.growth, k), _lerp(prev.depth, cur.depth, k),
                     _lerp(prev.health, cur.health, kh), pose, cur.counter), prev, kp

    def _weather(self, t: float) -> dict:
        i = self._beat_at(t)
        st = self.t[i]
        k = _ease((t - st.start) / 1.2)
        def amount(w):
            return {"storm": 1.0, "rain": 0.55}.get(w, 0.0)
        prev = self.weather[i - 1] if i > 0 else "night"
        cur = self.weather[i]
        rain = _lerp(amount(prev), amount(cur), k)
        dawn = _lerp(1.0 if prev == "dawn" else 0.0, 1.0 if cur == "dawn" else 0.0, k)
        storm = _lerp(1.0 if prev == "storm" else 0.0, 1.0 if cur == "storm" else 0.0, k)
        return {"rain": rain, "dawn": dawn, "storm": storm}

    # ---------- drawing ----------
    def _sky(self, frame: Image.Image, t: float, wx: dict) -> None:
        d = ImageDraw.Draw(frame, "RGBA")
        dawn, rain = wx["dawn"], wx["rain"]
        if dawn > 0:  # warm horizon glow
            for y in range(0, GROUND, 6):
                k = (y / GROUND) ** 3
                col = (int(_lerp(20, 120, k)), int(_lerp(20, 78, k)), int(_lerp(22, 52, k)))
                d.rectangle((0, y, W, y + 6), fill=col + (int(255 * dawn * 0.85),))
        star_a = max(0.0, 1 - rain * 1.4 - dawn)
        for x, y, r, ph in self.stars:
            a = star_a * (0.45 + 0.4 * math.sin(t * 1.5 + ph))
            if a > 0.03:
                d.ellipse((x - r, y - r, x + r, y + r), fill=(230, 230, 225, int(255 * a)))
        # moon (fades with rain and dawn)
        ma = max(0.0, 1 - rain * 1.2 - dawn)
        if ma > 0.02:
            mx, my = 905, 175
            g = Image.new("RGBA", self.glow.size, (240, 240, 230, 0))
            g.putalpha(self.glow.point(lambda v: int(v * 0.35 * ma)))
            frame.alpha_composite(g, (mx - self.glow.width // 2, my - self.glow.height // 2))
            d.ellipse((mx - 36, my - 36, mx + 36, my + 36), fill=(245, 245, 238, int(255 * ma)))
        if dawn > 0.02:  # rising sun
            sy = GROUND - 30 - 220 * dawn
            g = Image.new("RGBA", self.glow.size, GOLD + (0,))
            g.putalpha(self.glow.point(lambda v: int(v * 0.6 * dawn)))
            frame.alpha_composite(g.resize((640, 640)), (W // 2 - 320, int(sy) - 320))
            d.ellipse((W / 2 - 60, sy - 60, W / 2 + 60, sy + 60), fill=GOLD + (int(255 * dawn),))
        if wx["storm"] > 0.5:  # lightning flashes
            for ft in (0.0, 2.7, 5.9):
                if 0 < (t * 1.0 + ft) % 6.5 < 0.12:
                    d.rectangle((0, 0, W, GROUND), fill=(255, 255, 255, 60))

    def _rain(self, frame: Image.Image, t: float, wx: dict) -> None:
        amt = wx["rain"]
        if amt < 0.02:
            return
        d = ImageDraw.Draw(frame, "RGBA")
        n = int(len(self.rain) * amt)
        slant = 0.25 + 0.35 * wx["storm"]
        for x, y, sp in self.rain[:n]:
            yy = (y + t * 1500 * sp) % (GROUND + 60) - 60
            xx = x - (yy * slant) % W if False else x - yy * slant * 0.3
            d.line((xx, yy, xx - 40 * slant, yy + 46), fill=(200, 205, 215, int(110 * amt)), width=2)

    def _ground(self, d: ImageDraw.ImageDraw) -> None:
        y = GROUND * SS
        d.line((0, y, W * SS, y), fill=WHITE + (230,), width=3 * SS)
        for x in range(10, W, 18):
            h = 10 if x % 54 else 16
            d.line((x * SS, y, x * SS, y - h * SS), fill=WHITE + (150,), width=2 * SS)

    def _draw_roots(self, d, j: int, cx: float, depth: float, scale: float = 1.0) -> None:
        if depth <= 0.01:
            return
        for x0, y0, x1, y1, t0, t1, w in self.roots[j]:
            if t0 >= depth:
                continue
            k = min(1.0, (depth - t0) / max(1e-6, t1 - t0))
            ex, ey = x0 + (x1 - x0) * k, y0 + (y1 - y0) * k
            sx = scale * (0.62 + 0.22 * depth)
            d.line(((cx + x0 * sx) * SS, (GROUND + y0 * scale) * SS, (cx + ex * sx) * SS, (GROUND + ey * scale) * SS),
                   fill=WHITE + (220,), width=max(1, int(w * 0.6 * SS)))

    def _tree(self, d, j: int, cx: float, s: State, sway: float) -> None:
        self._draw_roots(d, j, cx, s.depth, scale=1.75)
        g = 0.25 + 0.75 * s.growth
        fall = (1 - s.health) * math.radians(80) * (-1 if j == 0 else 1) + sway
        trunk = 90 + 230 * g
        ox, oy = cx, GROUND

        def P_(x, y):
            px, py = _rot(cx + x, GROUND - y, ox, oy, fall)
            return px * SS, py * SS
        d.line((P_(0, 0), P_(0, trunk)), fill=WHITE + (255,), width=int(10 * g + 4) * SS)
        for bx in (-0.5, -0.2, 0.2, 0.5):  # branches into the crown
            d.line((P_(0, trunk * 0.72), P_(bx * 90 * g, trunk + 10)), fill=WHITE + (255,), width=4 * SS)
        cr = 125 * g
        ccx, ccy = 0, trunk + cr * 0.55
        circles = [(ccx + dx * cr, ccy + dy * cr, r * cr) for dx, dy, r in self.crowns[j]]
        for x, y, r in circles:  # outline pass
            px, py = P_(x, y)
            d.ellipse((px - (r + 5) * SS, py - (r + 5) * SS, px + (r + 5) * SS, py + (r + 5) * SS), fill=(70, 70, 70, 255))
        for x, y, r in circles:
            px, py = P_(x, y)
            d.ellipse((px - r * SS, py - r * SS, px + r * SS, py + r * SS), fill=GREY + (255,))
        for x, y, r in circles[::2]:
            px, py = P_(x, y)
            r2 = r * 0.55
            d.ellipse((px - r2 * SS, py - r2 * SS, px + r2 * SS, py + r2 * SS), fill=(178, 178, 172, 255))

    def _house(self, d, j: int, cx: float, s: State, sway: float) -> None:
        dep = s.depth
        if dep > 0.02:  # foundation: solid rock block going down
            fh = 40 + 380 * dep
            d.rectangle(((cx - 150) * SS, GROUND * SS, (cx + 150) * SS, (GROUND + fh) * SS), fill=(60, 60, 62, 255),
                        outline=WHITE + (200,), width=3 * SS)
            for k in range(1, 5):
                y = GROUND + fh * k / 5
                d.line(((cx - 150) * SS, y * SS, (cx + 150) * SS, (y + 12) * SS), fill=(95, 95, 98, 255), width=2 * SS)
        else:  # sand: a soft dotted mound
            for k in range(70):
                rx = random.Random(k).uniform(-150, 150)
                ry = random.Random(k + 99).uniform(0, 26)
                d.ellipse(((cx + rx - 3) * SS, (GROUND + ry - 3) * SS, (cx + rx + 3) * SS, (GROUND + ry + 3) * SS),
                          fill=(120, 116, 104, 255))
        g = 0.3 + 0.7 * s.growth
        fall = (1 - s.health)
        ang = fall * math.radians(35) * (-1 if j == 0 else 1) + sway * 0.2
        sink = fall * 70
        w, h = 240 * g, 170 * g
        ox = cx + (-w / 2 if j == 0 else w / 2)

        def P_(x, y):
            px, py = _rot(cx + x, GROUND + sink - y, ox, GROUND + sink, ang)
            return px * SS, py * SS
        body = [P_(-w / 2, 0), P_(w / 2, 0), P_(w / 2, h), P_(-w / 2, h)]
        roof = [P_(-w / 2 - 20, h), P_(w / 2 + 20, h), P_(0, h + 120 * g)]
        d.polygon(body, fill=(48, 48, 50, 255), outline=WHITE + (255,), width=4 * SS)
        d.polygon(roof, fill=(48, 48, 50, 255), outline=WHITE + (255,), width=4 * SS)
        d.polygon([P_(-20 * g, 0), P_(20 * g, 0), P_(20 * g, 75 * g), P_(-20 * g, 75 * g)], outline=WHITE + (255,), width=3 * SS)
        lit = GOLD + (int(255 * s.health),) if s.health > 0.3 else (70, 70, 70, 255)
        d.polygon([P_(45 * g, 90 * g), P_(85 * g, 90 * g), P_(85 * g, 130 * g), P_(45 * g, 130 * g)], fill=lit)

    def _lamp(self, frame, d, j: int, cx: float, s: State) -> None:
        x, y = cx, GROUND
        d.ellipse(((x - 60) * SS, (y - 46) * SS, (x + 60) * SS, (y - 4) * SS), fill=(70, 70, 72, 255),
                  outline=WHITE + (255,), width=3 * SS)
        d.line(((x + 50) * SS, (y - 36) * SS, (x + 90) * SS, (y - 52) * SS), fill=WHITE + (255,), width=5 * SS)
        oil = max(0.0, min(1.0, s.growth))  # oil level shown as a gauge under the ground line
        d.rectangle(((x - 50) * SS, (y + 40) * SS, (x + 50) * SS, (y + 340) * SS), outline=WHITE + (180,), width=3 * SS)
        top = y + 334 - 288 * oil  # an empty lamp has no gold bar (Pillow refuses an upside-down box)
        if oil > 0.005:
            d.rectangle(((x - 44) * SS, top * SS, (x + 44) * SS, (y + 334) * SS), fill=GOLD + (200,))
        flame = s.health * min(1.0, oil * 3 + 0.2)
        if flame > 0.03:
            fx, fy = x + 92, y - 60
            g = Image.new("RGBA", self.glow.size, GOLD + (0,))
            g.putalpha(self.glow.point(lambda v: int(v * 0.55 * flame)))
            big = g.resize((int(700 * flame) + 2, int(700 * flame) + 2))
            frame.alpha_composite(big, (int(fx - big.width / 2), int(fy - big.height / 2)))
            fh = 46 * flame
            d.polygon([((fx - 13 * flame) * SS, fy * SS), ((fx + 13 * flame) * SS, fy * SS), (fx * SS, (fy - fh) * SS)],
                      fill=(255, 222, 150, 255))
            d.ellipse(((fx - 13 * flame) * SS, (fy - 12 * flame) * SS, (fx + 13 * flame) * SS, (fy + 12 * flame) * SS),
                      fill=(255, 222, 150, 255))

    def _plant(self, d, j: int, cx: float, s: State, sway: float) -> None:
        self._draw_roots(d, j, cx, s.depth, scale=1.1)
        g = s.growth
        droop = (1 - s.health) * math.radians(70) * (-1 if j == 0 else 1) + sway * 0.5
        hgt = 40 + 330 * g
        col = WHITE if s.health > 0.5 else (140, 140, 132)
        prev = (cx * SS, GROUND * SS)
        steps = 12
        pts = []
        for k in range(1, steps + 1):
            f = k / steps
            ang = droop * f * f
            x, y = cx + math.sin(ang) * hgt * f, GROUND - math.cos(ang) * hgt * f
            pts.append((x, y))
            d.line((prev, (x * SS, y * SS)), fill=col + (255,), width=5 * SS)
            prev = (x * SS, y * SS)
        for k in range(2, steps, 3):  # leaves
            x, y = pts[k]
            for side in (-1, 1):
                lx, ly = x + side * 46 * g, y - 20 * g
                d.line(((x) * SS, y * SS, lx * SS, ly * SS), fill=col + (255,), width=4 * SS)
                d.ellipse(((lx - 14 * g) * SS, (ly - 7 * g) * SS, (lx + 14 * g) * SS, (ly + 7 * g) * SS), fill=col + (255,))
        if g > 0.75 and s.health > 0.5:  # head of grain
            x, y = pts[-1]
            for k in range(6):
                d.ellipse(((x - 10) * SS, (y - 22 - k * 16) * SS, (x + 10) * SS, (y - 4 - k * 16) * SS), fill=GOLD + (255,))

    def _figure(self, d, cx: float, pose_a: str, pose_b: str, k: float, t: float, burden: float = 0.0,
                mirror: bool = False) -> None:
        a, b = P[pose_a], P[pose_b]
        pts = {n: (_lerp(a[n][0], b[n][0], k), _lerp(a[n][1], b[n][1], k)) for n in a}
        breathe = 0.006 * math.sin(t * 2.2)
        if pose_b == "walk":
            sw = math.sin(t * 6) * 0.06
            pts["lf"] = (pts["lf"][0] + sw, pts["lf"][1])
            pts["rf"] = (pts["rf"][0] - sw, pts["rf"][1])
        s = FIG_H

        def X(n):
            x, y = pts[n]
            if n in ("head", "neck", "le", "lh", "re", "rh"):
                y += breathe
            return (cx + (-x if mirror else x) * s) * SS, (GROUND + y * s) * SS
        lw = 9 * SS
        for seg in (("neck", "hip"), ("neck", "le"), ("le", "lh"), ("neck", "re"), ("re", "rh"),
                    ("hip", "lk"), ("lk", "lf"), ("hip", "rk"), ("rk", "rf")):
            d.line((X(seg[0]), X(seg[1])), fill=WHITE + (255,), width=lw, joint="curve")
        for n in ("lh", "rh", "lf", "rf", "hip", "neck"):
            x, y = X(n)
            d.ellipse((x - lw / 2, y - lw / 2, x + lw / 2, y + lw / 2), fill=WHITE + (255,))
        hx, hy = X("head")
        r = 0.085 * s * SS
        d.ellipse((hx - r, hy - r, hx + r, hy + r), fill=WHITE + (255,))
        if burden > 0.02:  # a heavy stone on the back
            nx, ny = X("neck")
            br = (25 + 70 * burden) * SS
            bx, by = nx + (-0.12 if mirror else 0.12) * s * SS, ny - br * 0.7
            d.ellipse((bx - br, by - br * 0.85, bx + br, by + br * 0.85), fill=(95, 95, 98, 255), outline=WHITE + (220,), width=3 * SS)

    def _labels(self, d, t: float, idx: int) -> None:
        f = self.label_font
        while max(d.textlength(_spaced(x), font=f) for x in (self.s.left_label, self.s.right_label)) > 390 and f.size > 22:
            f = _font(f.size - 2)
        for j, (cx, label) in enumerate(zip(COLS, (self.s.left_label, self.s.right_label))):
            text = _spaced(label)
            d.text((cx - d.textlength(text, font=f) / 2, 250), text, font=f, fill=WHITE + (245,))
            c = self._counter(t, idx, j)
            ct = _spaced(c)
            d.text((cx - d.textlength(ct, font=self.counter_font) / 2, 318), ct, font=self.counter_font,
                   fill=(150, 150, 146, 255))

    def _counter(self, t: float, idx: int, j: int) -> str:
        import re
        cur = self.states[idx][j].counter
        prev = self.states[idx - 1][j].counter if idx > 0 else re.sub(r"\d[\d,]*", "1", cur, count=1)
        m1, m0 = re.search(r"\d[\d,]*", cur), re.search(r"\d[\d,]*", prev)
        if not m1 or not m0:
            return cur
        a, b = int(m0.group().replace(",", "")), int(m1.group().replace(",", ""))
        st = self.t[idx]
        k = _ease((t - st.start) / max(0.3, (st.end - st.start) * 0.85))
        v = int(round(_lerp(a, b, k)))
        return cur[: m1.start()] + f"{v:,}" + cur[m1.end():]

    def _captions(self, d, t: float, idx: int) -> None:
        words = self.t[idx].words
        if not words or t < words[0].start or t > words[-1].end + 0.3:
            return
        cur = next((k for k, w in enumerate(words) if w.start <= t < w.end), len(words) - 1)
        c0 = (cur // 3) * 3
        chunk = words[c0:c0 + 3]
        f = self.cap_font
        texts = [w.text.upper() for w in chunk]
        space = d.textlength(" ", font=f)
        lines, line, lw = [], [], 0.0
        for k, tx in enumerate(texts):
            w = d.textlength(tx, font=f)
            if line and lw + space + w > W - 220:
                lines.append(line)
                line, lw = [], 0.0
            lw += (space if line else 0) + w
            line.append(k)
        lines.append(line)
        y = 440 if len(lines) == 1 else 410
        for ln in lines:
            total = sum(d.textlength(texts[k], font=f) for k in ln) + space * (len(ln) - 1)
            x = (W - total) / 2
            for k in ln:
                hot = c0 + k == cur
                d.text((x, y), texts[k], font=f, fill=GOLD if hot else WHITE, stroke_width=6, stroke_fill=BG)
                x += d.textlength(texts[k], font=f) + space
            y += int(f.size * 1.3)

    def _end_card(self, frame: Image.Image, a: float) -> None:
        if a <= 0.01:
            return
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        from .grace_render import _wrap
        mlines = _wrap(d, self.s.moral.upper(), self.moral_font, W - 220)
        verse = "“" + self.s.verse_text.strip().strip('"“”') + "”"
        vlines = _wrap(d, verse, self.verse_font, W - 240)
        mh = len(mlines) * 66
        vh = len(vlines) * 48
        top = 1150
        d.rounded_rectangle((70, top - 50, W - 70, top + mh + vh + 150), radius=28, fill=(10, 10, 12, 215),
                            outline=(80, 80, 80, 255), width=2)
        y = top
        for ln in mlines:
            d.text(((W - d.textlength(ln, font=self.moral_font)) / 2, y), ln, font=self.moral_font, fill=GOLD + (255,))
            y += 66
        y += 30
        for ln in vlines:
            d.text(((W - d.textlength(ln, font=self.verse_font)) / 2, y), ln, font=self.verse_font, fill=WHITE + (255,))
            y += 48
        ref = _spaced(self.s.verse_reference)
        d.text(((W - d.textlength(ref, font=self.verse_font)) / 2, y + 16), ref, font=self.verse_font, fill=(160, 160, 155, 255))
        if a < 0.999:
            layer.putalpha(layer.getchannel("A").point(lambda v: int(v * a)))
        frame.alpha_composite(layer)

    def frame(self, t: float) -> Image.Image:
        idx = self._beat_at(t)
        wx = self._weather(t)
        frame = self.base.convert("RGBA")
        self._sky(frame, t, wx)
        hi = Image.new("RGBA", (W * SS, H * SS), (0, 0, 0, 0))
        d = ImageDraw.Draw(hi)
        sway_amp = 0.015 + 0.06 * wx["storm"] + 0.02 * wx["rain"]
        lamp_layers = []
        for j, cx in enumerate(COLS):
            s, prev, kp = self._side(t, idx, j)
            sway = math.sin(t * 2.4 + j) * sway_amp
            if self.obj == "house":
                self._house(d, j, cx, s, sway)
            elif self.obj == "lamp":
                lamp_layers.append((j, cx, s))
            elif self.obj == "plant":
                self._plant(d, j, cx, s, sway)
            elif self.obj == "burden":
                pass
            else:
                self._tree(d, j, cx, s, sway)
            off = 185 if self.obj == "house" else (165 if self.obj == "tree" else 120)
            fx = cx + (off if j == 0 else -off)
            if self.obj == "burden":
                fx = cx
            self._figure(d, fx, prev.pose, s.pose, kp, t + j, s.growth if self.obj == "burden" else 0.0,
                         mirror=(j == 1))
        self._ground(d)
        frame.alpha_composite(hi.resize((W, H), Image.LANCZOS))
        if lamp_layers:
            dd = ImageDraw.Draw(frame, "RGBA")
            for j, cx, s in lamp_layers:
                lamp = Image.new("RGBA", (W * SS, H * SS), (0, 0, 0, 0))
                self._lamp(frame, ImageDraw.Draw(lamp), j, cx, s)
                frame.alpha_composite(lamp.resize((W, H), Image.LANCZOS))
        self._rain(frame, t, wx)
        d1 = ImageDraw.Draw(frame)
        self._labels(d1, t, idx)
        last = len(self.t) - 1
        if idx == last:
            self._end_card(frame, _ease((t - self.t[last].start - 0.4) / 0.9))
        if t < TITLE_HOLD:  # cover frame: big title over the opening scene
            self._title(frame, 1.0 if t < TITLE_HOLD - 0.4 else (TITLE_HOLD - t) / 0.4)
        else:
            self._captions(d1, t, idx)
        # brand at the very bottom of the frame area above the Shorts UI
        bf = self.counter_font
        brand = _spaced(self.channel)
        d1.text(((W - d1.textlength(brand, font=bf)) / 2, 150), brand, font=bf, fill=(120, 120, 116, 255))
        rgb = frame.convert("RGB")
        fade = _ease((self.duration - t) / 0.8)  # no fade-in: the first frame is the cover
        if fade < 0.999:
            rgb = Image.blend(Image.new("RGB", rgb.size, (0, 0, 0)), rgb, fade)
        return rgb

    def render(self, audio: Path, out: Path) -> Path:
        out.parent.mkdir(parents=True, exist_ok=True)
        cmd = ["ffmpeg", "-y", "-loglevel", "error",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(self.fps), "-i", "-",
               "-i", str(audio),
               "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-b:a", "192k", "-af", "apad", "-t", f"{self.duration:.2f}",
               "-movflags", "+faststart", str(out)]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        for n in range(int(self.duration * self.fps)):
            proc.stdin.write(self.frame(n / self.fps).tobytes())
        proc.stdin.close()
        if proc.wait() != 0:
            raise RuntimeError("ffmpeg failed")
        return out

    def _title(self, frame: Image.Image, a: float) -> None:
        from .grace_render import _wrap
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        f = _font(78)
        lines = _wrap(d, self.s.thumbnail_text.upper(), f, W - 140)
        y = 590 - len(lines) * 46
        for k, ln in enumerate(lines):
            d.text(((W - d.textlength(ln, font=f)) / 2, y), ln, font=f,
                   fill=GOLD if k == len(lines) - 1 else WHITE, stroke_width=6, stroke_fill=BG)
            y += 94
        if a < 0.999:
            layer.putalpha(layer.getchannel("A").point(lambda v: int(v * max(0.0, a))))
        frame.alpha_composite(layer)

    def thumbnail(self, out: Path) -> Path:
        # the moment of the test: end of the stormiest beat
        storm = [i for i, w in enumerate(self.weather) if w in ("storm", "rain")]
        i = storm[-1] if storm else max(0, len(self.t) - 2)
        t = self.t[i].end - 0.05
        img = self.frame(t).convert("RGBA")
        d = ImageDraw.Draw(img)
        # cover the captions area with sky and put the big text there
        d.rectangle((0, 440, W, 760), fill=BG + (235,))
        from .grace_render import _wrap
        f = _font(84)
        lines = _wrap(d, self.s.thumbnail_text.upper(), f, W - 140)
        y = 600 - len(lines) * 50
        for k, ln in enumerate(lines):
            d.text(((W - d.textlength(ln, font=f)) / 2, y), ln, font=f, fill=GOLD if k == len(lines) - 1 else WHITE,
                   stroke_width=5, stroke_fill=BG)
            y += 100
        img.convert("RGB").save(out, quality=92)
        return out
