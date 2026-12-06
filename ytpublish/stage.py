"""Daily Grace "stage" style: stick figures that act out a Bible truth.

A minimal black-and-white world (night sky, ground line, silhouettes) where
white stick figures really do things: walk, run, kneel, pray, hug, carry a
burden, drop it at the cross, give bread, help someone up, knock on a door.
Claude directs each beat (who is on stage, where they move, what they do,
which props and setting, the camera); this module animates it with a small
skeleton (forward kinematics, walk and run cycles, pose blending).
"""
from __future__ import annotations

import glob
import html
import math
import random
import re
import subprocess
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont
from pydantic import BaseModel, Field

from .voice import SlideTiming

# ====================================================================== script
ACTIONS = {
    "stand": "standing still",
    "walk": "walks to x (if x == from_x on a 'track' camera beat: walks on the spot while the world scrolls)",
    "run": "runs to x",
    "kneel": "kneels upright",
    "pray": "kneels, head bowed, hands together",
    "worship": "stands, face and both arms lifted to heaven, swaying",
    "bow": "bows deeply from the waist",
    "sit": "sits on the ground, knees up",
    "sit_sad": "sits hunched, head down on knees (lonely, ashamed, hopeless)",
    "lie": "lies on the ground (sick, hurt, dead, resting)",
    "sleep": "lies asleep (zZz)",
    "fall": "stumbles and falls face down",
    "rise": "gets up from lying/sitting/kneeling to standing",
    "weep": "stands crying, hands over face (tears fall)",
    "look_up": "stands looking up at the sky",
    "reach_up": "stretches one arm up to heaven, longing",
    "open_arms": "arms wide open, welcoming",
    "hug": "embraces target",
    "give": "holds out the item in 'holding' to target; it passes to target",
    "receive": "holds out both hands to receive",
    "help_up": "bends down and reaches out a hand to target (target should 'rise' in the same beat)",
    "carry": "carries the 'holding' item in both arms (walks if x changes)",
    "wave": "waves",
    "point": "points ahead at something",
    "knock": "knocks on a door",
    "push": "pushes hard against something",
    "wash_feet": "kneels and washes target's feet",
    "sow": "walks scattering seed",
    "jump": "jumps for joy",
    "turn_away": "stands with back turned, arms crossed (pride, refusal)",
    "dig": "digs with a spade",
}
ITEMS = ["", "bread", "coins", "stone", "lamp", "cross", "sheep", "bible", "jar", "heart", "crown", "staff",
         "seed", "basin", "robe", "ring", "net", "sword", "spade"]
PROPS = {
    "cross": "a wooden cross on a small hill (state 'glow' = radiant)",
    "tomb": "rock tomb with a round stone (state 'open' = stone rolled away, light inside)",
    "house": "small house with a lit window (state 'dark' = unlit, 'broken' = collapsed)",
    "tree": "a tree (state 'dark' = withered/bare)",
    "well": "a stone well",
    "door": "a standing door (state 'open' = swung open, warm light pours out)",
    "table": "table with bread and a cup",
    "rock": "a big boulder",
    "sheep": "a sheep",
    "pig": "a pig",
    "lamp": "an oil lamp on a stand (state 'dark' = gone out)",
    "boat": "a small fishing boat (use with setting 'sea')",
    "fire": "a small campfire",
    "coins": "a pile of gold coins",
    "star": "a bright star high in the sky",
    "gate": "a gateway, size 0.6 = narrow gate, 1.5 = wide gate",
    "signpost": "a signpost (put words in 'label')",
    "idol": "a statue on a plinth (things people put before God; name it in 'label', e.g. 'MONEY')",
    "crown": "a crown on a cushion",
    "ladder": "a tall ladder reaching up (trying to reach God by our own effort)",
    "pit": "a deep pit in the ground",
    "plant": "a young plant (size = how grown, state 'dark' = withered)",
}
SETTINGS = ["hills", "city", "desert", "sea", "field", "garden", "room", "road", "mountain", "plain"]
SKIES = ["night", "dark", "dawn", "golden", "storm", "rain"]
CAMERAS = ["wide", "close", "push", "track"]
EFFECTS = ["sparkles", "hearts", "rays", "light_rain", "shake", "flash"]


class Prop(BaseModel):
    kind: str = Field(description="One of: " + ", ".join(PROPS))
    x: float = Field(description="0-1 across the screen (0.5 = centre)")
    size: float = Field(1.0, description="0.5-1.6, default 1")
    state: str = Field("", description="'' or glow/open/dark/broken as listed for the prop")
    label: str = Field("", description="Optional 1-2 words shown on/above the prop, in caps, e.g. 'PRIDE', 'NARROW WAY'")


class Actor(BaseModel):
    id: str = Field(description="Stable id across beats, e.g. 'son', 'father', 'you', 'jesus', 'friend'")
    label: str = Field("", description="Optional tag above the head, 1-2 words in caps ('YOU', 'FATHER'). Show it the first time an actor appears, then leave it ''.")
    look: str = Field("plain", description="plain (white man), woman (white, in a dress and head covering), elder (old man with a beard, slightly stooped), child (small), glow (warm golden light: ONLY for Jesus), shadow (grey: sin, the old self, a tempter, a crowd member)")
    x: float = Field(description="Where the actor is at the END of this beat, 0-1 (use -0.15 / 1.15 to leave the screen)")
    from_x: float = Field(-1, description="Where the actor STARTS this beat (-0.15 / 1.15 = walks in from off screen). -1 = continue from where they were")
    action: str = Field(description="One of: " + ", ".join(ACTIONS))
    facing: str = Field("auto", description="left, right or auto (auto = the way they move, else towards their target)")
    target: str = Field("", description="Actor id this action is aimed at (hug, give, help_up, wash_feet, or who to face)")
    holding: str = Field("", description="Item in hand: " + ", ".join(i for i in ITEMS if i))
    burden: float = Field(0.0, description="0-1: size of a heavy stone tied on the back (sin, guilt, worry). Drop it to 0 and it falls off and rolls away")
    chained: bool = Field(False, description="Wrists in heavy chains. Set false in a later beat and the chains burst apart")
    heart: str = Field("", description="Heart shown on the chest: '' (none), 'stone' (grey, hard), 'dark', 'glow' (golden, alive)")
    says: str = Field("", description="Optional speech bubble, at most 4 words, e.g. 'FATHER, I'M SORRY'. Use sparingly (2-3 per Short)")


class Beat(BaseModel):
    narration: str = Field(description="What the narrator says during this beat: 1-2 short spoken sentences (beats last 4-7 s)")
    setting: str = Field(description="Background: " + ", ".join(SETTINGS) + ". Changing it is a scene cut")
    sky: str = Field(description="One of: " + ", ".join(SKIES))
    camera: str = Field(description="wide (whole stage), close (zoom on the focus actor), push (slow dramatic zoom in), track (world scrolls past walkers: a journey)")
    focus: str = Field("", description="Actor id the camera is about (close/push); '' = all")
    light_on: str = Field("", description="Actor id that a beam of light from heaven shines on (God's presence, grace, a call), or ''")
    effects: list[str] = Field(default_factory=list, description="Any of: " + ", ".join(EFFECTS))
    props: list[Prop] = Field(default_factory=list, description="Objects on stage in this beat (repeat them in every beat they stay)")
    actors: list[Actor] = Field(description="Everyone on stage in this beat (1-4). Repeat actors in every beat they stay on stage")


class StageScript(BaseModel):
    story_key: str = Field(description="Short unique id, e.g. 'prodigal-father-runs'")
    story_title: str = Field(description="Name of this Short for our records, 2-6 words")
    bible_reference: str = Field(description="Main Bible passage, e.g. 'Luke 15:11-32'")
    hook_line: str = Field(description="The first spoken sentence: a question or a striking moment that stops the scroll")
    beats: list[Beat] = Field(description="8-11 beats that tell the story through action")
    cover_beat: int = Field(description="Index (0-based) of the most striking beat, used for the thumbnail")
    moral: str = Field(description="The truth in at most 9 words, shown on screen")
    verse_text: str = Field(description="One key verse quoted word for word from the World English Bible (public domain), at most 30 words")
    verse_reference: str = Field(description="Reference of verse_text")
    title: str = Field(description="YouTube title, max 70 chars, curiosity-driven, ends with #Shorts")
    description: str = Field(description="2-3 warm sentences about the truth, then the Bible references")
    tags: list[str] = Field(description="10-15 search tags")
    thumbnail_text: str = Field(description="2-5 words for the cover, e.g. 'He ran to him'")


SYSTEM_PROMPT = """You are the writer AND director of "Daily Grace", a YouTube Shorts channel of tiny animated
films. Minimal black-and-white world: night sky, a white ground line, soft silhouettes. White stick figures
ACT the story out. You direct every beat: who is on stage, where they move, what they do, what props
are there, the setting, the sky, the camera. The animation engine follows your directions exactly.

Each Short is about {seconds} seconds read aloud at a calm pace (about {words} words), in 8-11 beats.

THE ONE RULE: show, don't tell. Every beat must show someone DOING something that carries the meaning:
walking away, running home, kneeling in prayer, carrying a heavy stone of guilt, dropping it at the cross,
giving bread, washing feet, helping a fallen person up, knocking at a door, chains bursting. Never two
figures just standing and comparing. Use at least 7 different actions, at least 2 settings (scene cuts),
and at least 3 camera styles across the Short. The figures should move across the stage in most beats
(change x, use from_x to bring people in from off screen).

The heart of every Short is ONE pure Bible truth, made so simple a seven-year-old understands it, and
deep enough that an adult feels it. Two ways to build a Short:
1. Act out a Bible story faithfully (the prodigal son, the good Samaritan, the lost sheep, Peter's denial
   and restoration, Zacchaeus, the widow's offering, Jesus washing feet, the empty tomb, Naaman,
   Joseph forgiving his brothers, the paralysed man lowered through the roof...), then turn it to the
   viewer: "You are the son. And the Father is still running."
2. A modern parable of a Bible truth, with a figure labelled 'YOU' (a burden of sin dropped at the cross;
   a heart of stone made new; a ladder of good works that cannot reach heaven while grace comes down;
   the narrow gate; an idol labelled 'MONEY' toppling; the one who forgives vs the one chained by bitterness).

Visual language you can use:
- burden (stone on the back) for guilt, worry, sin: it falls and rolls away when dropped to 0 (at the cross, in prayer).
- chained: true, then false = set free.
- heart: stone -> glow = a new heart (Ezekiel 36:26). dark -> glow = forgiven.
- light_on: a beam from heaven on someone = God sees them, calls them, is with them. God the Father is
  NEVER drawn as a figure: only light, rays, a voice. Jesus may appear as a figure with look 'glow'
  (only Jesus has glow). Angels only as light.
- look 'shadow' for sin, the old self, the crowd, a tempter. 'child' for children.
- give + holding passes an item (bread, coins, robe, ring...) to the target; help_up + target 'rise'.
- speech bubbles ('says') sparingly, at most 4 words, for the punch moments.
- camera: open wide or push; close for emotion; track for journeys (walkers walk on the spot, the world
  scrolls); wide for the ending.
- sky tells the mood: dark/storm for sin and trouble, dawn and golden for grace and new life.
- effects: sparkles (joy, forgiveness), hearts (love), rays (glory, behind light_on or the cross),
  light_rain (grace falling), shake (a shock), flash (a sudden moment).

Story shape: beat 1 = the hook in action (something already happening, never a calm empty stage). Build
tension, the turning point (where grace comes in), then the truth named plainly for the viewer's life
("Your burden can't come off by trying harder. It falls off at the cross."). Last beat: the verse with its
reference, and "Follow for more." on a calm wide shot.

Faithfulness: stay true to the Bible text; don't add events, words or outcomes to a Bible story that
are not in it (small staging details are fine). Every teaching must be grounded in Scripture; quote
verse_text word for word from the World English Bible with the right reference. Warm, hopeful, never
preachy, shaming, scary or divisive. No denominational arguments, no politics. No hashtags or emojis in
narration. Use short words and short sentences; no church jargon.

Hook first: a sharp line in your own words, never copied from these instructions.

Choose a story or truth NOT in the list already used. {source}"""

THEMES = [
    "a parable Jesus told, acted out (lost son, lost sheep, good Samaritan, two builders, unforgiving servant...)",
    "carrying the burden of sin to the cross (Matthew 11:28, 1 Peter 2:24)",
    "a miracle of Jesus acted out, then what it means for us",
    "taking up your cross daily and denying yourself (Luke 9:23)",
    "humility: the way up is down (Philippians 2, John 13 foot washing)",
    "forgiving others from the heart (Matthew 18)",
    "a heart of stone made new (Ezekiel 36:26, 2 Corinthians 5:17)",
    "an Old Testament story of faith acted out (Joseph, David, Ruth, Daniel, Naaman, Elijah...)",
    "being faithful in small things when no one sees (Luke 16:10, Matthew 6:6)",
    "judging others vs the log in your own eye (Matthew 7:3-5)",
    "freedom from sin, not only forgiveness (Romans 6, John 8:36)",
    "seeking God's approval instead of people's (Galatians 1:10, John 5:44)",
    "God's discipline as a Father's love (Hebrews 12:5-11)",
    "serving God or money (Matthew 6:24, the rich young ruler)",
    "Jesus knocking at the door (Revelation 3:20)",
    "the narrow gate and the wide road (Matthew 7:13-14)",
    "giving thanks in everything (1 Thessalonians 5:18, the ten lepers)",
    "Peter's fall and restoration: failure is not the end",
]

PURE_BIBLE = "Today's theme suggestion: {theme}."
CFC_SOURCE = """Today's Short is inspired by this article by Zac Poonen (cfcindia.com), titled "{title}".
Take ONE central truth from it that is clearly taught in Scripture, and build the Short on the Bible
passages behind it (quote Scripture, not the article; don't copy its wording or mention the author in the
narration). If the article's main idea is hard to show simply, pick another truth from it.

<article>
{text}
</article>"""


def write_script(cfg: dict, used: list[str], theme: str, article: dict | None = None) -> StageScript:
    import anthropic

    sc = cfg["script"]
    seconds = sc.get("target_seconds", 55)
    source = (CFC_SOURCE.format(title=article["title"], text=article["text"]) if article
              else PURE_BIBLE.format(theme=theme))
    system = SYSTEM_PROMPT.format(seconds=seconds, words=int(seconds * 2.4), source=source)
    used_text = "\n".join(f"- {u}" for u in used[-200:]) or "(none yet)"
    response = anthropic.Anthropic().beta.messages.create(
        model=sc["model"], max_tokens=16000, timeout=600,
        betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        output_config={"effort": sc.get("effort", "medium"),
                       "format": {"type": "json_schema", "schema": strict_schema(StageScript)}},
        system=system,
        messages=[{"role": "user", "content": f"Already used:\n{used_text}\n\nDirect today's Short."}],
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("Script generation stopped: refusal")
    text = "".join(b.text for b in response.content if getattr(b, "type", "") == "text")
    return StageScript.model_validate_json(text)


def strict_schema(model) -> dict:
    """JSON schema with every field required and no defaults (optional fields make the
    structured-output grammar too complex for the API)."""
    schema = model.model_json_schema()

    def walk(node):
        if isinstance(node, dict):
            if node.get("type") is not None or "$ref" in node or "items" in node:
                node.pop("default", None)
                if isinstance(node.get("title"), str):
                    node.pop("title")
            if node.get("type") == "object" and "properties" in node:
                node["required"] = list(node["properties"])
                node["additionalProperties"] = False
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    walk(schema)
    return schema


# ---------------------------------------------------------------- cfcindia.com
CFC = "https://cfcindia.com"
CFC_UA = "Mozilla/5.0 (compatible; DailyGraceShorts/1.0)"


def _fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": CFC_UA})
    with urllib.request.urlopen(req, timeout=40) as r:
        return r.read().decode("utf-8", "replace")


def _plain(fragment: str) -> str:
    fragment = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", fragment, flags=re.S | re.I)
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", fragment))).strip()


def cfc_article(used_urls: set[str], seed: int) -> dict | None:
    """A Zac Poonen article (Word For The Week or Articles) not used before, as plain text."""
    links: list[str] = []
    for page in ("/word-for-the-week", "/article", "/word-for-the-week?page=1", "/article?page=1"):
        try:
            body = _fetch(CFC + page)
        except Exception as exc:
            print(f"[cfc] {page}: {exc}")
            continue
        for m in re.finditer(r'href="(?:https?://(?:www\.)?cfcindia\.com)?(/(?:wftw|article)/[A-Za-z0-9\-_%]+)"', body):
            u = CFC + m.group(1)
            if u not in links and u not in used_urls:
                links.append(u)
    random.Random(seed).shuffle(links)
    for url in links[:6]:
        try:
            body = _fetch(url)
        except Exception as exc:
            print(f"[cfc] {url}: {exc}")
            continue
        tm = re.search(r"<h1[^>]*>(.*?)</h1>", body, re.S) or re.search(r"<title>(.*?)</title>", body, re.S)
        title = _plain(tm.group(1)).split("|")[0].strip() if tm else url.rsplit("/", 1)[-1]
        paras = [_plain(p) for p in re.findall(r"<p[^>]*>(.*?)</p>", body, re.S)]
        text = "\n".join(p for p in paras if len(p) > 60)
        if len(text) > 800:
            print(f"[cfc] article: {title} ({url}, {len(text)} chars)")
            return {"url": url, "title": title, "text": text[:9000]}
    return None


# ===================================================================== drawing
SS = 2
W, H = 1080, 1920
GROUND = 1480
FIG = 380          # stick figure height in px at camera zoom 1
K = FIG / 300      # size of props and items relative to the original design
ANCHOR_Y = 1290    # screen y the camera's world anchor maps to
TITLE_HOLD = 1.8
WHITE = (238, 238, 232)
WARM = (255, 232, 180)
GOLD = (244, 200, 110)
GREY = (125, 125, 130)
BG = (14, 14, 18)
EARTH = (16, 16, 19)
MONO = ["/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Bold.ttf"]
SANS = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"]


def _font(size: int, pats=MONO) -> ImageFont.FreeTypeFont:
    for pat in pats:
        hits = glob.glob(pat)
        if hits:
            return ImageFont.truetype(hits[0], size)
    return ImageFont.load_default(size)


def _ease(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def _lerp(a, b, k):
    return a + (b - a) * k


def _spaced(text: str) -> str:
    return " ".join(text.upper())


def _wrap(d, text: str, font, max_w: int) -> list[str]:
    lines, cur = [], ""
    for w in text.split():
        trial = f"{cur} {w}".strip()
        if cur and d.textlength(trial, font=font) > max_w:
            lines.append(cur)
            cur = w
        else:
            cur = trial
    return lines + ([cur] if cur else [])


# ---------------------------------------------------------------- skeleton
# Angles in degrees. torso: lean from vertical (+ = forward). head: tilt from the torso (+ = bowed).
# Arms (a1 = near arm, a2 = far arm): upper arm relative to the torso, measured from hanging straight
# down (+ = swinging forward); forearm relative to the upper arm (+ = elbow bends forward/up).
# Legs: thigh measured from straight down (+ = forward); shin relative to the thigh (- = knee bends back).
KEYS = ["torso", "head", "a1u", "a1f", "a2u", "a2f", "l1t", "l1s", "l2t", "l2s", "lift"]


def _pose(**kw) -> dict:
    base = dict(torso=0, head=0, a1u=10, a1f=8, a2u=-8, a2f=8, l1t=4, l1s=0, l2t=-4, l2s=0, lift=0)
    base.update(kw)
    return base


KNEEL_LEGS = dict(l1t=14, l1s=-100, l2t=8, l2s=-96)
SIT_LEGS = dict(l1t=135, l1s=-92, l2t=128, l2s=-86)
POSES = {
    "stand": _pose(),
    "kneel": _pose(**KNEEL_LEGS, a1u=6, a2u=-4),
    "pray": _pose(**KNEEL_LEGS, torso=8, head=24, a1u=38, a1f=108, a2u=34, a2f=112),
    "worship": _pose(torso=-6, head=-22, a1u=162, a1f=8, a2u=146, a2f=14),
    "bow": _pose(torso=72, head=8, a1u=-66, a1f=6, a2u=-58, a2f=8, l1t=-6, l2t=-10),
    "sit": _pose(**SIT_LEGS, torso=-4, a1u=58, a1f=20, a2u=50, a2f=24),
    "sit_sad": _pose(**SIT_LEGS, torso=26, head=50, a1u=46, a1f=40, a2u=40, a2f=46),
    "lie": _pose(torso=-90, head=-6, a1u=172, a1f=0, a2u=176, a2f=0, l1t=90, l1s=0, l2t=88, l2s=-6),
    "sleep": _pose(torso=-90, head=-6, a1u=172, a1f=0, a2u=176, a2f=0, l1t=90, l1s=-30, l2t=86, l2s=-10),
    "fall": _pose(torso=92, head=-10, a1u=10, a1f=10, a2u=-10, a2f=10, l1t=-88, l1s=0, l2t=-92, l2s=-10),
    "weep": _pose(torso=14, head=36, a1u=26, a1f=138, a2u=20, a2f=146),
    "look_up": _pose(head=-34, a1u=6, a2u=-6),
    "reach_up": _pose(head=-30, torso=-4, a1u=168, a1f=6, a2u=-6, a2f=10),
    "open_arms": _pose(head=-6, a1u=112, a1f=6, a2u=100, a2f=8, l1t=10, l2t=-8),
    "hug": _pose(torso=8, head=14, a1u=72, a1f=40, a2u=88, a2f=30),
    "give": _pose(torso=10, head=10, a1u=82, a1f=4, a2u=-6, a2f=10, l1t=14, l2t=-10),
    "receive": _pose(torso=8, head=14, a1u=58, a1f=34, a2u=52, a2f=38),
    "help_up": _pose(torso=52, head=-12, a1u=-12, a1f=6, a2u=-40, a2f=20, l1t=26, l1s=-14, l2t=-14, l2s=-24),
    "carry": _pose(torso=4, a1u=42, a1f=72, a2u=36, a2f=78),
    "wave": _pose(a1u=152, a1f=24),
    "point": _pose(head=-4, a1u=96, a1f=0),
    "knock": _pose(torso=4, a1u=84, a1f=72, l1t=10, l2t=-6),
    "push": _pose(torso=36, head=-14, a1u=70, a1f=18, a2u=64, a2f=22, l1t=18, l1s=-20, l2t=-30, l2s=-6),
    "wash_feet": _pose(**KNEEL_LEGS, torso=48, head=10, a1u=10, a1f=8, a2u=4, a2f=12),
    "jump": _pose(torso=-4, head=-14, a1u=158, a1f=10, a2u=150, a2f=12, l1t=20, l1s=-40, l2t=10, l2s=-50),
    "turn_away": _pose(head=-6, a1u=64, a1f=110, a2u=58, a2f=116),
    "dig": _pose(torso=40, head=10, a1u=40, a1f=20, a2u=30, a2f=40, l1t=24, l1s=-18, l2t=-14, l2s=-10),
    "sow": _pose(a1u=70, a1f=10),
}
POSES["rise"] = POSES["stand"]
POSES["walk"] = POSES["stand"]
POSES["run"] = POSES["stand"]
L_THIGH, L_SHIN, L_TORSO, L_UARM, L_FARM, L_NECK, R_HEAD = 0.25, 0.25, 0.34, 0.165, 0.165, 0.035, 0.085


def _gait(phase: float, run: bool) -> dict:
    s, c = math.sin(phase), math.cos(phase)
    if run:
        return dict(torso=16, head=-4, l1t=46 * s + 8, l2t=-46 * s + 8,
                    l1s=-(20 + 80 * max(0.0, math.sin(phase + 1.4))), l2s=-(20 + 80 * max(0.0, math.sin(phase + 1.4 + math.pi))),
                    a1u=-55 * s, a1f=85, a2u=55 * s, a2f=85, lift=0.03 * abs(c))
    return dict(torso=4, head=0, l1t=26 * s, l2t=-26 * s,
                l1s=-(6 + 38 * max(0.0, math.sin(phase + 1.2))), l2s=-(6 + 38 * max(0.0, math.sin(phase + 1.2 + math.pi))),
                a1u=-22 * s, a1f=14, a2u=22 * s, a2f=14, lift=0.0)


def _blend(a: dict, b: dict, k: float) -> dict:
    return {key: _lerp(a.get(key, 0), b.get(key, 0), k) for key in KEYS}


def _fk(p: dict, f: int) -> dict:
    """Joint positions in figure units, hip at the origin, y down. f = +1 faces right."""
    def down(ang, length, ox, oy):  # angle from straight down, + = forward
        r = math.radians(ang)
        return ox + math.sin(r) * length * f, oy + math.cos(r) * length

    def up(ang, length, ox, oy):  # angle from straight up, + = forward
        r = math.radians(ang)
        return ox + math.sin(r) * length * f, oy - math.cos(r) * length

    pts = {"hip": (0.0, 0.0)}
    pts["neck"] = up(p["torso"], L_TORSO, 0, 0)
    pts["sh"] = up(p["torso"], L_TORSO * 0.9, 0, 0)
    pts["head"] = up(p["torso"] + p["head"], L_NECK + R_HEAD, *pts["neck"])
    for arm in ("1", "2"):
        u = p["torso"] + p[f"a{arm}u"]
        pts[f"e{arm}"] = down(u, L_UARM, *pts["sh"])
        pts[f"h{arm}"] = down(u + p[f"a{arm}f"], L_FARM, *pts[f"e{arm}"])
    for leg in ("1", "2"):
        th = p[f"l{leg}t"]
        pts[f"k{leg}"] = down(th, L_THIGH, 0, 0)
        pts[f"f{leg}"] = down(th + p[f"l{leg}s"], L_SHIN, *pts[f"k{leg}"])
    low = max(pts["f1"][1], pts["f2"][1], pts["k1"][1], pts["k2"][1], pts["hip"][1], pts["neck"][1],
              pts["head"][1] + R_HEAD)
    lift = p.get("lift", 0)
    return {k: (x, y - low - lift) for k, (x, y) in pts.items()}


def _heart_poly(cx, cy, s):
    pts = []
    for k in range(40):
        t = 2 * math.pi * k / 40
        x = 16 * math.sin(t) ** 3
        y = -(13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t))
        pts.append((cx + x * s / 16, cy + y * s / 16))
    return pts


class _Cam:
    def __init__(self, cx: float, cy: float, z: float, shake=(0.0, 0.0)):
        self.cx, self.cy, self.z = cx, cy, z
        self.sx, self.sy = shake

    def p(self, x, y):  # world -> hi-res screen
        return (((x - self.cx) * self.z + W / 2 + self.sx) * SS, ((y - self.cy) * self.z + ANCHOR_Y + self.sy) * SS)

    def s(self, v):  # world length -> hi-res length
        return v * self.z * SS

    def screen(self, x, y):  # world -> 1x screen
        a, b = self.p(x, y)
        return a / SS, b / SS


# ---------------------------------------------------------------- renderer
class StageRenderer:
    def __init__(self, script: StageScript, timings: list[SlideTiming], channel: str, fps: int = 30):
        self.s, self.t, self.channel, self.fps = script, timings, channel, fps
        self.W, self.H = W, H
        self.duration = timings[-1].end + 1.6
        self.beats = script.beats
        rnd = random.Random(7)
        self.stars = [(rnd.uniform(0, W), rnd.uniform(0, GROUND - 60), rnd.uniform(1, 2.6), rnd.uniform(0, 6.3))
                      for _ in range(150)]
        self.rain = [(rnd.uniform(-200, W + 200), rnd.uniform(0, H), rnd.uniform(0.7, 1.3)) for _ in range(260)]
        self.motes = [(rnd.uniform(0, 1), rnd.uniform(0, 1), rnd.uniform(0.5, 1.5), rnd.uniform(0, 6.3)) for _ in range(70)]
        self.glow = self._glow_img(256)
        self.skies = {k: self._sky_img(k) for k in SKIES}
        self.sets = {k: self._setting_img(k) for k in SETTINGS}
        self.beam = self._beam_img()
        vg = Image.new("L", (W // 4, H // 4), 0)
        ImageDraw.Draw(vg).ellipse((-W // 8, -H // 16, W // 4 + W // 8, H // 4 + H // 16), fill=255)
        vg = vg.filter(ImageFilter.GaussianBlur(60)).resize((W, H))
        self.vignette = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        self.vignette.putalpha(vg.point(lambda v: int((255 - v) * 0.55)))
        self.f_label = _font(30)
        self.f_brand = _font(30)
        self.f_ref = _font(26)
        self.f_cap = _font(54, SANS)
        self.f_bubble = _font(30, SANS)
        self.f_prop = _font(26)
        self.f_moral = _font(52, SANS)
        self.f_verse = _font(36)
        self._plan()
        # the reference under the brand: the first passage only if several are listed
        ref = _spaced(self.s.bible_reference)
        if ImageDraw.Draw(Image.new("RGB", (1, 1))).textlength(ref, font=self.f_ref) > W - 120:
            ref = _spaced(re.split(r"[;,]", self.s.bible_reference)[0].strip())
        self._ref_text = ref

    # ------------------------------------------------------------ planning
    def _plan(self) -> None:
        """Resolve start/end positions, facing and interaction spacing for every actor in every beat."""
        self.plan: list[dict[str, dict]] = []
        prev: dict[str, dict] = {}
        for i, b in enumerate(self.beats):
            cut = i > 0 and b.setting != self.beats[i - 1].setting
            cur: dict[str, dict] = {}
            byid = {a.id: a for a in b.actors}
            for a in b.actors:
                action = a.action if a.action in POSES else "stand"
                x1 = float(a.x)
                tgt = byid.get(a.target) if a.target else None
                p0 = prev.get(a.id)
                if a.from_x is not None and a.from_x >= -0.5 and a.from_x != -1:
                    x0 = float(a.from_x)
                elif p0 and not cut:
                    x0 = p0["x1"]
                else:
                    x0 = x1
                if tgt and action in ("hug", "give", "help_up", "wash_feet", "receive"):
                    gap = {"hug": 0.1, "give": 0.16, "help_up": 0.14, "wash_feet": 0.13, "receive": 0.16}[action]
                    tx = cur[tgt.id]["x1"] if tgt.id in cur else float(tgt.x)
                    if not (tgt.target == a.id and tgt.id not in cur and tgt.action in ("hug", "give", "receive")):
                        side = -1 if float(a.x) < float(tgt.x) or (a.x == tgt.x and x0 <= tx) else 1
                        x1 = tx + side * gap
                interact = tgt is not None and action in ("hug", "give", "help_up", "wash_feet", "receive", "knock", "point")
                if a.facing in ("left", "right"):
                    f = -1 if a.facing == "left" else 1
                elif interact:
                    tx = cur[tgt.id]["x1"] if tgt.id in cur else float(tgt.x)
                    f = 1 if tx > x1 else -1
                elif abs(x1 - x0) > 0.03:
                    f = 1 if x1 > x0 else -1
                elif tgt is not None:
                    tx = cur[tgt.id]["x1"] if tgt.id in cur else float(tgt.x)
                    f = 1 if tx > x1 else -1
                elif p0 and not cut:
                    f = p0["f"]
                else:
                    f = 1 if x1 < 0.5 else -1
                if action == "turn_away" and a.facing == "auto":
                    f = -f
                run = action == "run"
                speed = (560 if run else 240) / W
                dist = abs(x1 - x0)
                bl = max(0.5, self.t[i].end - self.t[i].start)
                travel = min(bl * 0.92, dist / speed) if dist > 0.002 else 0.0
                cur[a.id] = dict(a=a, action=action, x0=x0, x1=x1, f=f, travel=travel, run=run,
                                 enter=(p0 is None or cut), scale=0.68 if a.look == "child" else 1.0)
            # actors that leave this beat fade out at its start
            self.plan.append(cur)
            prev = cur

    def _beat_at(self, t: float) -> int:
        for i, st in enumerate(self.t):
            if t < st.end:
                return i
        return len(self.t) - 1

    # ------------------------------------------------------------ static images
    @staticmethod
    def _glow_img(r: int) -> Image.Image:
        g = Image.new("L", (2 * r, 2 * r), 0)
        ImageDraw.Draw(g).ellipse((r * 0.5, r * 0.5, r * 1.5, r * 1.5), fill=255)
        return g.filter(ImageFilter.GaussianBlur(r / 4))

    def _sky_img(self, kind: str) -> Image.Image:
        top, hor = {
            "night": ((10, 12, 22), (30, 32, 46)), "dark": ((5, 5, 7), (14, 14, 17)),
            "dawn": ((26, 24, 44), (196, 124, 72)), "golden": ((44, 34, 30), (236, 186, 104)),
            "storm": ((16, 16, 20), (44, 44, 50)), "rain": ((20, 22, 28), (48, 50, 58)),
        }[kind]
        img = Image.new("RGB", (W, H), EARTH)
        d = ImageDraw.Draw(img)
        for y in range(0, GROUND + 4, 4):
            k = (y / GROUND) ** 2.2
            d.rectangle((0, y, W, y + 4), fill=tuple(int(_lerp(top[c], hor[c], k)) for c in range(3)))
        if kind in ("storm", "rain"):  # heavy cloud banks
            cl = Image.new("L", (W, H), 0)
            cd = ImageDraw.Draw(cl)
            rnd = random.Random(kind)
            for _ in range(26):
                x, y, r = rnd.uniform(-100, W + 100), rnd.uniform(-40, 420), rnd.uniform(90, 200)
                cd.ellipse((x - r * 1.6, y - r * 0.7, x + r * 1.6, y + r * 0.7), fill=rnd.randint(110, 200))
            cl = cl.filter(ImageFilter.GaussianBlur(40))
            img.paste(Image.new("RGB", (W, H), (60, 60, 68)), (0, 0), cl)
        if kind == "golden":  # glory from above
            g = self.glow.resize((1500, 1500))
            layer = Image.new("RGB", (W, H), (255, 226, 160))
            mask = Image.new("L", (W, H), 0)
            mask.paste(g.point(lambda v: int(v * 0.6)), (W // 2 - 750, -950))
            img.paste(layer, (0, 0), mask)
        # underground strata
        d = ImageDraw.Draw(img)
        d.rectangle((0, GROUND, W, H), fill=EARTH)
        for k, y0 in enumerate((GROUND + 110, GROUND + 240, GROUND + 380)):
            d.line([(x, y0 + 7 * math.sin(x / 130 + k)) for x in range(0, W + 20, 20)], fill=(28, 28, 32), width=2)
        return img

    def _setting_img(self, kind: str) -> Image.Image:
        """Silhouettes behind the stage, 2W wide so 'track' beats can scroll it."""
        w2 = W * 2
        img = Image.new("RGBA", (w2, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        rnd = random.Random(kind)
        far, near = (40, 42, 54, 255), (27, 28, 36, 255)
        g = GROUND

        def hills(col, base, amp, freq, ph):
            pts = [(x, base - amp * (0.6 + 0.4 * math.sin(x * freq + ph)) - amp * 0.3 * math.sin(x * freq * 2.7 + ph))
                   for x in range(0, w2 + 10, 10)]
            d.polygon(pts + [(w2, g), (0, g)], fill=col)

        def olive(x, base, s, col):
            d.line((x, base, x + 6 * s, base - 60 * s), fill=col, width=int(10 * s))
            for _ in range(7):
                ox, oy, r = rnd.uniform(-50, 50) * s, rnd.uniform(-130, -70) * s, rnd.uniform(26, 44) * s
                d.ellipse((x + ox - r * 1.3, base + oy - r, x + ox + r * 1.3, base + oy + r), fill=col)

        def palm(x, base, s, col):
            top = (x + 30 * s, base - 260 * s)
            d.line([(x, base), (x + 12 * s, base - 130 * s), top], fill=col, width=int(9 * s))
            for a in range(0, 360, 45):
                r = math.radians(a)
                d.line([top, (top[0] + math.cos(r) * 90 * s, top[1] + math.sin(r) * 40 * s + 25 * s)], fill=col, width=int(7 * s))

        if kind in ("hills", "field", "road", "garden"):
            hills(far, g - 120, 110, 1 / 260, 0.4)
            hills(near, g - 30, 60, 1 / 170, 2.0)
        if kind == "mountain":
            for k, (cx, hh, col) in enumerate([(300, 640, far), (900, 520, far), (1500, 700, far), (2000, 560, far),
                                                (600, 380, near), (1250, 420, near), (1800, 360, near)]):
                d.polygon([(cx - hh * 0.9, g), (cx, g - hh), (cx + hh * 0.9, g)], fill=col)
                d.polygon([(cx - hh * 0.18, g - hh * 0.8), (cx, g - hh), (cx + hh * 0.18, g - hh * 0.8)],
                          fill=(70, 72, 84, 255) if col == far else (50, 52, 62, 255))
        if kind == "city":
            x = 0
            while x < w2:
                bw, bh = rnd.randint(70, 160), rnd.randint(120, 330)
                d.rectangle((x, g - bh, x + bw, g), fill=far)
                if rnd.random() < 0.35:
                    d.ellipse((x + bw * 0.15, g - bh - bw * 0.35, x + bw * 0.85, g - bh + bw * 0.35), fill=far)
                for _ in range(rnd.randint(0, 3)):
                    wx, wy = x + rnd.uniform(10, bw - 26), g - rnd.uniform(30, bh - 20)
                    d.rectangle((wx, wy, wx + 14, wy + 20), fill=(150, 120, 70, 255) if rnd.random() < 0.6 else (60, 60, 70, 255))
                x += bw + rnd.randint(-10, 20)
            d.rectangle((0, g - 70, w2, g), fill=near)
            for x in range(0, w2, 46):
                d.rectangle((x, g - 92, x + 24, g - 70), fill=near)
        if kind == "desert":
            hills(far, g - 70, 80, 1 / 300, 1.0)
            hills(near, g - 10, 40, 1 / 200, 3.0)
            for x in (180, 820, 1330, 1900):
                palm(x, g - 20, rnd.uniform(0.8, 1.1), near)
        if kind == "garden":
            for x in range(80, w2, 260):
                olive(x + rnd.uniform(-40, 40), g - 10, rnd.uniform(1.1, 1.6), near)
        if kind == "field":
            for x in range(0, w2, 9):
                hh = rnd.uniform(26, 60)
                d.line((x, g, x + rnd.uniform(-6, 6), g - hh), fill=(58, 56, 48, 255), width=2)
                d.ellipse((x - 3, g - hh - 10, x + 5, g - hh + 4), fill=(74, 70, 56, 255))
        if kind == "road":
            for x in range(120, w2, 360):  # milestones and bushes along the way
                d.rounded_rectangle((x, g - 70, x + 34, g), radius=12, fill=(52, 52, 60, 255))
                bx = x + 180
                for dx, r in ((-30, 30), (0, 42), (34, 28)):
                    d.ellipse((bx + dx - r, g - r * 1.4, bx + dx + r, g + r * 0.4), fill=(34, 35, 44, 255))
        if kind == "sea":
            hills(far, g - 150, 50, 1 / 400, 0.2)
            d.rectangle((0, g - 150, w2, H), fill=(18, 22, 32, 255))
            for k in range(30):
                y = g - 140 + k * k * 1.2
                d.line([(x, y + 3 * math.sin(x / 40 + k)) for x in range(0, w2, 16)], fill=(40, 48, 66, 255), width=2)
        if kind == "room":
            d.rectangle((0, 0, w2, g), fill=(26, 24, 26, 255))
            for x in range(0, w2, 90):  # stone wall
                for y in range(0, g, 60):
                    off = 45 if (y // 60) % 2 else 0
                    d.rectangle((x + off, y, x + off + 88, y + 58), outline=(34, 32, 34, 255), width=2)
            for wx in (W * 0.72, W * 1.72):  # window onto the sky
                d.rectangle((wx - 90, g - 780, wx + 90, g - 540), fill=(0, 0, 0, 0), outline=(60, 56, 54, 255), width=10)
                d.line((wx, g - 780, wx, g - 540), fill=(60, 56, 54, 255), width=8)
                d.line((wx - 90, g - 660, wx + 90, g - 660), fill=(60, 56, 54, 255), width=8)
            d.rectangle((0, g - 4, w2, g + 6), fill=(46, 42, 40, 255))
        return img

    def _beam_img(self) -> Image.Image:
        h = GROUND + 40
        m = Image.new("L", (520, h), 0)
        d = ImageDraw.Draw(m)
        for y in range(0, h, 4):
            k = y / h
            half = 60 + 170 * k
            d.rectangle((260 - half, y, 260 + half, y + 4), fill=int(120 * (0.35 + 0.65 * k)))
        return m.filter(ImageFilter.GaussianBlur(28))

    # ------------------------------------------------------------ camera
    def _cam_target(self, i: int, t: float) -> tuple[float, float, float]:
        b = self.beats[i]
        st = self.t[i]
        kind = b.camera if b.camera in CAMERAS else "wide"
        ids = [b.focus] if b.focus and b.focus in self.plan[i] else list(self.plan[i])
        xs = [self.plan[i][k]["x1"] for k in ids] or [0.5]
        fx = min(max(sum(xs) / len(xs) * W, 300), W - 300)
        if kind == "close":
            return fx, GROUND - FIG * 0.55, 1.45
        if kind == "push":
            k = _ease((t - st.start) / max(1.0, st.end - st.start + 0.6))
            return _lerp(W / 2, fx, k * 0.8), _lerp(ANCHOR_Y, GROUND - FIG * 0.55, k), 1.0 + 0.3 * k
        return W / 2, ANCHOR_Y, 1.0

    def _camera(self, t: float) -> _Cam:
        i = self._beat_at(t)
        cx, cy, z = self._cam_target(i, t)
        st = self.t[i]
        cut = i > 0 and self.beats[i].setting != self.beats[i - 1].setting
        if i > 0 and not cut:
            k = _ease((t - st.start) / 0.9)
            if k < 1:
                px, py, pz = self._cam_target(i - 1, self.t[i - 1].end)
                cx, cy, z = _lerp(px, cx, k), _lerp(py, cy, k), _lerp(pz, z, k)
        shake = (0.0, 0.0)
        if "shake" in self.beats[i].effects:
            a = max(0.0, 1 - (t - st.start) / 1.2)
            shake = (math.sin(t * 61) * 14 * a, math.cos(t * 47) * 10 * a)
        return _Cam(cx, cy, z, shake)

    def _scroll(self, t: float) -> float:
        total = 0.0
        for i, st in enumerate(self.t):
            if self.beats[i].camera != "track":
                continue
            a, b = st.start, min(st.end, t)
            if b > a:
                total += (b - a) * 170
        return total

    # ------------------------------------------------------------ actors
    def _actor_state(self, i: int, aid: str, t: float) -> dict:
        pl = self.plan[i][aid]
        st = self.t[i]
        lt = t - st.start
        a: Actor = pl["a"]
        track = self.beats[i].camera == "track"
        moving = pl["travel"] > 0 and lt < pl["travel"]
        if pl["travel"] > 0:
            k = min(1.0, lt / pl["travel"])
            k = k if pl["run"] or pl["action"] in ("walk", "sow", "carry") else _ease(k)
            x = _lerp(pl["x0"], pl["x1"], k)
        else:
            x = pl["x1"]
        x *= W
        action = pl["action"]
        gait_on = moving or (track and action in ("walk", "run", "carry", "sow"))
        if gait_on:
            run = pl["run"]
            dist = abs(pl["x1"] - pl["x0"]) * W * min(1.0, lt / pl["travel"]) if pl["travel"] else 0
            if track and not moving:
                dist = lt * 170 + i * 50
            phase = dist / (FIG * (0.62 if run else 0.42)) * math.pi
            g = _gait(phase, run)
            if action in POSES and action not in ("walk", "run", "stand"):
                if action == "carry":
                    keep = {k: POSES["carry"][k] for k in ("a1u", "a1f", "a2u", "a2f")}
                    g.update(keep)
                if a.burden > 0.05:
                    g["torso"] += 14
            if a.burden > 0.3 and not run:
                g["torso"] += 12
            pose = _blend(POSES["stand"], g, 1.0)
        else:
            pose = self._action_pose(i, aid, action, lt)
        # blend from the previous beat's final pose
        prevp = None
        if i > 0 and aid in self.plan[i - 1] and not pl["enter"]:
            prevp = self._settled_pose(i - 1, aid)
        delay = 0.0
        if action in ("rise", "fall"):
            delay = (st.end - st.start) * 0.3
        if prevp is not None:
            k = _ease((lt - delay) / (1.1 if action == "rise" else 0.5))
            if k < 1:
                pose = _blend(prevp, pose, k)
        if a.look == "elder" and action not in ("lie", "sleep", "fall"):
            pose["torso"] += 7
            pose["head"] += 4
        # fade in for actors appearing in place
        alpha = 1.0
        if pl["enter"] and i > 0:  # beat 0 is the cover frame: everyone visible at once
            off = pl["x0"] < 0 or pl["x0"] > 1
            alpha = 1.0 if off else _ease(lt / 0.6)
        return dict(pose=pose, x=x, f=pl["f"], alpha=alpha, scale=pl["scale"], a=a, action=action, lt=lt,
                    moving=moving)

    def _action_pose(self, i, aid, action, lt) -> dict:
        p = dict(POSES.get(action, POSES["stand"]))
        bt = lt + i * 1.7
        if action == "worship":
            p["a1u"] += 8 * math.sin(bt * 2.0)
            p["a2u"] += 8 * math.sin(bt * 2.0 + 0.6)
            p["torso"] += 2 * math.sin(bt * 1.0)
        elif action == "weep":
            p["torso"] += 2.5 * math.sin(bt * 13)
            p["head"] += 2 * math.sin(bt * 13)
        elif action == "pray":
            p["head"] += 2 * math.sin(bt * 1.4)
        elif action == "wave":
            p["a1f"] = 24 + 34 * math.sin(bt * 9)
        elif action == "knock":
            p["a1f"] = 72 + 22 * max(0.0, math.sin(bt * 11)) * (1 if (bt % 2.2) < 1.2 else 0)
        elif action == "jump":
            ph = (bt * 2.2) % 1.0
            up = math.sin(ph * math.pi)
            p["lift"] = 0.22 * up
            p["l1s"] = -40 * (1 - up)
            p["l2s"] = -50 * (1 - up)
        elif action == "dig":
            ph = math.sin(bt * 3.2)
            p["torso"] = 30 + 18 * ph
            p["a1u"] = 30 + 30 * ph
            p["a2u"] = 20 + 30 * ph
        elif action == "push":
            p["torso"] += 3 * math.sin(bt * 5)
        elif action == "hug":
            p["head"] += 3 * math.sin(bt * 1.8)
        elif action == "help_up":
            k = _ease(lt / 1.4)
            p["a1u"] = _lerp(-12, 40, _ease((lt - 1.6) / 1.2)) if lt > 1.6 else -12
            p["torso"] = _lerp(52, 20, _ease((lt - 1.6) / 1.2))
            del k
        elif action == "sow":
            p["a1u"] = 40 + 50 * abs(math.sin(bt * 2.4))
        elif action == "wash_feet":
            p["a1u"] += 10 * math.sin(bt * 3)
            p["a2u"] += 10 * math.sin(bt * 3 + 1)
        elif action in ("stand", "look_up", "open_arms", "receive", "carry", "point", "give", "turn_away"):
            p["torso"] += 1.2 * math.sin(bt * 1.6)  # breathing
        return p

    def _settled_pose(self, i, aid) -> dict:
        pl = self.plan[i][aid]
        action = pl["action"]
        if action in ("walk", "run", "sow"):
            return dict(POSES["stand"])
        return self._action_pose(i, aid, action, self.t[i].end - self.t[i].start)

    def _actors_at(self, t: float) -> list[dict]:
        i = self._beat_at(t)
        out = [self._actor_state(i, aid, t) for aid in self.plan[i]]
        # actors from the previous beat who are gone now fade out
        if i > 0 and self.beats[i].setting == self.beats[i - 1].setting:
            lt = t - self.t[i].start
            for aid in self.plan[i - 1]:
                if aid not in self.plan[i] and lt < 0.6:
                    s = self._actor_state(i - 1, aid, self.t[i - 1].end - 0.001)
                    if 0 <= s["x"] <= W:
                        s["alpha"] *= 1 - _ease(lt / 0.6)
                        out.append(s)
        out.sort(key=lambda s: (s["a"].look != "glow", s["action"] in ("lie", "sleep", "fall")), reverse=True)
        return out

    def _burden_size(self, i, aid, lt) -> tuple[float, float]:
        """(size on the back, seconds since it fell or -1)."""
        cur = self.plan[i][aid]["a"].burden
        prev = self.plan[i - 1][aid]["a"].burden if i > 0 and aid in self.plan[i - 1] else cur
        drop_at = (self.t[i].end - self.t[i].start) * 0.35
        if prev > 0.05 and cur <= 0.05:
            return (prev, -1.0) if lt < drop_at else (0.0, lt - drop_at)
        return _lerp(prev, cur, _ease(lt / 1.0)), -1.0

    def _draw_actor(self, d, cam: _Cam, s: dict, t: float, i: int, fx_layer) -> None:
        a: Actor = s["a"]
        sc = s["scale"]
        pts = _fk(s["pose"], s["f"])
        al = int(255 * s["alpha"])
        if al <= 3:
            return
        fh = FIG * sc

        def P(n):
            x, y = pts[n]
            return cam.p(s["x"] + x * fh, GROUND + y * fh)
        col = {"glow": WARM, "shadow": (112, 112, 120), "elder": (222, 222, 216)}.get(a.look, WHITE)
        far = tuple(int(c * 0.78) for c in col)
        lw = cam.s(10 * sc * K)
        if a.look == "glow":  # soft halo
            hx, hy = P("hip")
            for r, aa in ((0.75, 18), (0.6, 22), (0.45, 26)):
                rr = cam.s(fh * r)
                cy = hy - cam.s(fh * 0.35)
                d.ellipse((hx - rr, cy - rr, hx + rr, cy + rr), fill=GOLD + (int(aa * s["alpha"]),))
        lt = s["lt"]
        bsize, fell = self._burden_size(i, a.id, lt) if a.id in self.plan[i] else (a.burden, -1)

        def seg(p, q, c):
            d.line((P(p), P(q)), fill=c + (al,), width=int(lw), joint="curve")
        # far limbs first
        seg("sh", "e2", far); seg("e2", "h2", far); seg("hip", "k2", far); seg("k2", "f2", far)
        if bsize > 0.03:  # stone tied on the back
            nx, ny = P("sh")
            hx, hy = P("hip")
            bx = (nx + hx) / 2 - s["f"] * cam.s((26 + 38 * bsize) * sc * K)
            by = (ny + hy) / 2 - cam.s(30 * sc)
            br = cam.s((22 + 40 * bsize) * sc * K)
            d.ellipse((bx - br, by - br * 0.85, bx + br, by + br * 0.85), fill=(88, 88, 92, al), outline=(200, 200, 196, al),
                      width=int(cam.s(3)))
            d.line(((bx + br * 0.2 * s["f"]), by - br * 0.5, nx, ny), fill=(150, 140, 120, al), width=int(cam.s(4)))
        if fell >= 0:  # the stone falls and rolls away
            k = min(1.0, fell / 2.4)
            bx0 = s["x"] - s["f"] * 70 * sc
            br = (22 + 40 * (self.plan[i - 1][a.id]["a"].burden if i > 0 and a.id in self.plan[i - 1] else 0.6)) * K
            yy = GROUND - br * 0.85 * sc - max(0.0, (1 - fell / 0.35)) * FIG * 0.4 * sc
            xx = bx0 - s["f"] * k * 520
            fade = 1 - _ease((fell - 1.6) / 0.8)
            if fade > 0.02:
                cx, cy = cam.p(xx, yy)
                rr = cam.s(br * sc)
                d.ellipse((cx - rr, cy - rr * 0.85, cx + rr, cy + rr * 0.85), fill=(88, 88, 92, int(al * fade)),
                          outline=(200, 200, 196, int(al * fade)), width=int(cam.s(3)))
                ang = -k * 9 * s["f"]
                d.line((cx, cy, cx + math.cos(ang) * rr * 0.7, cy + math.sin(ang) * rr * 0.6),
                       fill=(140, 140, 140, int(al * fade)), width=int(cam.s(3)))
        seg("hip", "neck", col)
        seg("hip", "k1", col); seg("k1", "f1", col)
        seg("sh", "e1", col); seg("e1", "h1", col)
        for n in ("h1", "h2", "f1", "f2", "hip", "neck", "e1", "k1"):
            x, y = P(n)
            r = lw / 2
            d.ellipse((x - r, y - r, x + r, y + r), fill=(col if n[-1] == "1" or n in ("hip", "neck") else far) + (al,))
        hx, hy = P("head")
        r = cam.s(R_HEAD * fh)
        d.ellipse((hx - r, hy - r, hx + r, hy + r), fill=col + (al,))
        f = s["f"]
        if a.look == "woman":  # dress from the waist and a head covering
            hpx, hpy = P("hip")
            shx, shy = P("sh")
            k1x, k1y = P("k1")
            k2x, k2y = P("k2")
            wx, wy = _lerp(hpx, shx, 0.35), _lerp(hpy, shy, 0.35)
            lowy = max(k1y, k2y) + (max(k1y, k2y) - hpy) * 0.45
            spread = abs(k1x - k2x) / 2 + lw * 2.4
            mx = (k1x + k2x) / 2
            if lowy - wy > lw * 3:
                d.polygon([(wx - lw * 0.9, wy), (wx + lw * 0.9, wy), (mx + spread, lowy), (mx - spread, lowy)], fill=col + (al,))
            d.chord((hx - r * 1.25, hy - r * 1.3, hx + r * 1.25, hy + r * 1.1), 150 if f > 0 else 210, 30 if f > 0 else 90,
                    fill=(150, 150, 160, al))
            d.line((hx - f * r * 0.9, hy - r * 0.3, hx - f * r * 1.5, hy + r * 1.6), fill=(150, 150, 160, al), width=int(lw * 0.8))
        elif a.look == "elder":  # beard
            d.polygon([(hx + f * r * 0.1, hy + r * 0.2), (hx + f * r * 0.95, hy + r * 0.25), (hx + f * r * 0.35, hy + r * 1.7)],
                      fill=(200, 200, 196, al))
        # heart on the chest
        if a.heart:
            cx, cy = P("sh")
            hpx, hpy = P("hip")
            cx, cy = cx * 0.7 + hpx * 0.3 + s["f"] * cam.s(4), cy * 0.7 + hpy * 0.3
            hs = cam.s(30 * sc)
            if a.heart == "glow":
                pulse = 1 + 0.12 * math.sin(t * 6)
                for k2, aa in ((2.4, 30), (1.8, 50)):
                    rr = hs * k2 * pulse
                    d.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), fill=GOLD + (int(aa * s["alpha"]),))
                d.polygon(_heart_poly(cx, cy, hs * pulse), fill=(255, 196, 96, al))
            else:
                fill = (100, 100, 104, al) if a.heart == "stone" else (20, 20, 24, al)
                d.polygon(_heart_poly(cx, cy, hs), fill=fill, outline=(190, 190, 190, al))
                if a.heart == "stone":
                    d.line((cx - hs * 0.4, cy - hs * 0.4, cx + hs * 0.1, cy + hs * 0.1), fill=(60, 60, 64, al), width=int(cam.s(3)))
        # chains
        self._chains(d, cam, s, P, i, al)
        # item in hand
        if a.holding:
            hx1, hy1 = P("h1")
            hx2, hy2 = P("h2")
            item = a.holding
            pos = ((hx1 + hx2) / 2, (hy1 + hy2) / 2) if s["action"] in ("carry", "receive", "hug") else (hx1, hy1)
            if s["action"] == "give" and a.target and a.target in self.plan[i]:
                k = _ease((lt - (self.t[i].end - self.t[i].start) * 0.45) / 0.7)
                if k > 0:
                    other = self._actor_state(i, a.target, t)
                    op = _fk(other["pose"], other["f"])
                    ox, oy = cam.p(other["x"] + op["h1"][0] * FIG * other["scale"], GROUND + op["h1"][1] * FIG * other["scale"])
                    pos = (_lerp(pos[0], ox, k), _lerp(pos[1], oy, k))
            self._item(d, cam, item, pos, s, al, P)
        if a.look == "child":
            pass

    def _chains(self, d, cam, s, P, i, al) -> None:
        a = s["a"]
        aid = a.id
        prev = self.plan[i - 1][aid]["a"].chained if i > 0 and aid in self.plan[i - 1] else a.chained
        lt = s["lt"]
        if not a.chained and not prev:
            return
        h1, h2 = P("h1"), P("h2")
        ball = cam.p(s["x"] - s["f"] * 90 * s["scale"], GROUND - 26)
        links = [h1, ((h1[0] + h2[0]) / 2, max(h1[1], h2[1]) + cam.s(24)), h2]
        if a.chained:
            d.line(links, fill=(150, 150, 156, al), width=int(cam.s(5)))
            d.line((links[1], ball), fill=(150, 150, 156, al), width=int(cam.s(5)))
            r = cam.s(26)
            d.ellipse((ball[0] - r, ball[1] - r, ball[0] + r, ball[1] + r), fill=(60, 60, 64, al), outline=(150, 150, 156, al),
                      width=int(cam.s(3)))
            for h in (h1, h2):
                d.ellipse((h[0] - cam.s(10), h[1] - cam.s(10), h[0] + cam.s(10), h[1] + cam.s(10)), outline=(170, 170, 176, al),
                          width=int(cam.s(4)))
            return
        # chains burst: pieces fly out and fade, the ball stays and fades
        brk = (self.t[i].end - self.t[i].start) * 0.3
        k = (lt - brk)
        if k < 0:
            d.line(links, fill=(150, 150, 156, al), width=int(cam.s(5)))
            d.line((links[1], ball), fill=(150, 150, 156, al), width=int(cam.s(5)))
            return
        fade = 1 - _ease(k / 1.4)
        if fade <= 0:
            return
        rnd = random.Random(aid)
        cx, cy = links[1]
        for _ in range(14):
            ang, sp = rnd.uniform(0, 6.28), rnd.uniform(140, 380)
            px = cx + math.cos(ang) * cam.s(sp * k)
            py = cy + math.sin(ang) * cam.s(sp * k) + cam.s(300 * k * k)
            rr = cam.s(7)
            d.ellipse((px - rr, py - rr * 0.6, px + rr, py + rr * 0.6), outline=(170, 170, 176, int(al * fade)), width=int(cam.s(3)))
        for _ in range(16):  # sparks of freedom
            ang, sp = rnd.uniform(0, 6.28), rnd.uniform(60, 260)
            px, py = cx + math.cos(ang) * cam.s(sp * k), cy + math.sin(ang) * cam.s(sp * k)
            rr = cam.s(4)
            d.ellipse((px - rr, py - rr, px + rr, py + rr), fill=GOLD + (int(255 * fade),))

    def _item(self, d, cam, item, pos, s, al, P) -> None:
        x, y = pos
        f = s["f"]
        u = cam.s(1) * s["scale"] * K
        wc = WHITE + (al,)
        if item == "bread":
            d.ellipse((x - 30 * u, y - 18 * u, x + 30 * u, y + 14 * u), fill=(196, 150, 90, al), outline=wc, width=int(2 * u))
            for k in (-12, 0, 12):
                d.line((x + k * u - 4 * u, y - 12 * u, x + k * u + 4 * u, y - 2 * u), fill=(120, 84, 40, al), width=int(3 * u))
        elif item == "coins":
            for k, (dx, dy) in enumerate(((-12, 0), (8, -6), (0, 10), (16, 8))):
                d.ellipse((x + (dx - 11) * u, y + (dy - 11) * u, x + (dx + 11) * u, y + (dy + 11) * u), fill=GOLD + (al,),
                          outline=(150, 110, 40, al), width=int(2 * u))
        elif item == "stone":
            d.ellipse((x - 24 * u, y - 18 * u, x + 24 * u, y + 18 * u), fill=(100, 100, 104, al), outline=wc, width=int(2 * u))
        elif item == "lamp":
            d.ellipse((x - 26 * u, y - 4 * u, x + 26 * u, y + 16 * u), fill=(90, 80, 70, al), outline=wc, width=int(2 * u))
            fx, fy = x + f * 26 * u, y - 4 * u
            for rr, aa in ((60, 40), (36, 70)):
                d.ellipse((fx - rr * u, fy - rr * u, fx + rr * u, fy + rr * u), fill=GOLD + (int(aa * al / 255),))
            d.polygon([(fx - 8 * u, fy), (fx + 8 * u, fy), (fx, fy - 26 * u)], fill=(255, 226, 150, al))
        elif item == "cross":  # carried over the shoulder
            sx, sy = P("sh")
            tx, ty = sx - f * 140 * u, sy - 150 * u
            bx, by = sx + f * 120 * u, sy + 180 * u
            d.line((tx, ty, bx, by), fill=(150, 120, 80, al), width=int(16 * u))
            mx, my = _lerp(tx, bx, 0.25), _lerp(ty, by, 0.25)
            d.line((mx - 60 * u, my - 52 * u, mx + 60 * u, my + 52 * u), fill=(150, 120, 80, al), width=int(14 * u))
        elif item == "sheep":  # on the shoulders
            sx, sy = P("neck")
            sy -= 30 * u
            for dx, dy, r in ((-30, 0, 24), (0, -10, 28), (30, 0, 24), (0, 10, 22), (-14, 8, 20), (16, 8, 20)):
                d.ellipse((sx + dx * u - r * u, sy + dy * u - r * u, sx + dx * u + r * u, sy + dy * u + r * u), fill=(226, 226, 220, al))
            hx = sx + f * 52 * u
            d.ellipse((hx - 14 * u, sy - 14 * u, hx + 14 * u, sy + 10 * u), fill=(60, 60, 64, al))
        elif item == "bible":
            d.rectangle((x - 22 * u, y - 28 * u, x + 22 * u, y + 28 * u), fill=(70, 46, 36, al), outline=wc, width=int(2 * u))
            d.line((x - 6 * u, y - 12 * u, x - 6 * u, y + 12 * u), fill=GOLD + (al,), width=int(3 * u))
            d.line((x - 14 * u, y - 4 * u, x + 2 * u, y - 4 * u), fill=GOLD + (al,), width=int(3 * u))
        elif item == "jar":
            d.polygon([(x - 18 * u, y - 30 * u), (x + 18 * u, y - 30 * u), (x + 26 * u, y + 10 * u), (x + 12 * u, y + 34 * u),
                       (x - 12 * u, y + 34 * u), (x - 26 * u, y + 10 * u)], fill=(150, 100, 70, al), outline=wc)
        elif item == "heart":
            for rr, aa in ((60, 40), (40, 60)):
                d.ellipse((x - rr * u, y - rr * u, x + rr * u, y + rr * u), fill=GOLD + (int(aa * al / 255),))
            d.polygon(_heart_poly(x, y, 30 * u), fill=(255, 196, 96, al))
        elif item == "crown":
            d.polygon([(x - 30 * u, y + 14 * u), (x - 30 * u, y - 16 * u), (x - 15 * u, y), (x, y - 24 * u), (x + 15 * u, y),
                       (x + 30 * u, y - 16 * u), (x + 30 * u, y + 14 * u)], fill=GOLD + (al,), outline=wc)
        elif item == "staff":
            d.line((x, y - 140 * u, x, y + 160 * u), fill=(170, 140, 100, al), width=int(8 * u))
            d.arc((x - 40 * u * f if f > 0 else x, y - 190 * u, x if f > 0 else x + 40 * u, y - 110 * u), 180, 0,
                  fill=(170, 140, 100, al), width=int(8 * u))
        elif item == "seed":
            d.ellipse((x - 20 * u, y - 16 * u, x + 20 * u, y + 20 * u), fill=(150, 130, 90, al), outline=wc)
            rnd = random.Random(int(s["lt"] * 8))
            for _ in range(6):
                k = rnd.random()
                px, py = x + f * k * 140 * u, y + (k * k) * 260 * u
                d.ellipse((px - 4 * u, py - 4 * u, px + 4 * u, py + 4 * u), fill=GOLD + (al,))
        elif item == "basin":
            d.chord((x - 40 * u, y - 20 * u, x + 40 * u, y + 40 * u), 0, 180, fill=(120, 120, 130, al), outline=wc)
        elif item == "robe":
            d.polygon([(x - 26 * u, y - 30 * u), (x + 26 * u, y - 30 * u), (x + 40 * u, y + 50 * u), (x - 40 * u, y + 50 * u)],
                      fill=(170, 60, 60, al), outline=GOLD + (al,), width=int(3 * u))
        elif item == "ring":
            for rr, aa in ((40, 50),):
                d.ellipse((x - rr * u, y - rr * u, x + rr * u, y + rr * u), fill=GOLD + (int(aa * al / 255),))
            d.ellipse((x - 14 * u, y - 14 * u, x + 14 * u, y + 14 * u), outline=GOLD + (al,), width=int(5 * u))
        elif item == "net":
            for k in range(-3, 4):
                d.line((x + k * 10 * u, y - 20 * u, x + k * 14 * u, y + 50 * u), fill=(190, 190, 180, al), width=int(2 * u))
            for k in range(0, 5):
                d.line((x - 30 * u - k * 2 * u, y - 20 * u + k * 17 * u, x + 30 * u + k * 2 * u, y - 20 * u + k * 17 * u),
                       fill=(190, 190, 180, al), width=int(2 * u))
        elif item == "sword":
            d.line((x, y, x + f * 120 * u, y - 120 * u), fill=(210, 210, 220, al), width=int(6 * u))
            d.line((x - 16 * u, y - 16 * u * -f, x + 16 * u, y + 16 * u * -f), fill=GOLD + (al,), width=int(6 * u))
        elif item == "spade":
            d.line((x, y - 60 * u, x + f * 50 * u, y + 120 * u), fill=(170, 140, 100, al), width=int(7 * u))
            ex, ey = x + f * 50 * u, y + 120 * u
            d.polygon([(ex - 20 * u, ey), (ex + 20 * u, ey), (ex + 12 * u, ey + 40 * u), (ex - 12 * u, ey + 40 * u)],
                      fill=(170, 170, 176, al))

    # ------------------------------------------------------------ props
    def _props_at(self, t: float) -> list[tuple[Prop, float]]:
        i = self._beat_at(t)
        lt = t - self.t[i].start
        cur = self.beats[i].props
        out = []
        cut = i > 0 and self.beats[i].setting != self.beats[i - 1].setting
        prevs = self.beats[i - 1].props if i > 0 and not cut else []
        key = lambda p: (p.kind, round(p.x, 1))
        pk = {key(p): p for p in prevs}
        for p in cur:
            if key(p) in pk or cut or i == 0:
                out.append((p, 1.0, pk.get(key(p))))
            else:
                out.append((p, _ease(lt / 0.8), None))
        ck = {key(p) for p in cur}
        for p in prevs:
            if key(p) not in ck and lt < 0.8:
                out.append((p, 1 - _ease(lt / 0.8), None))
        return [(p, a, old, i, lt) for p, a, old in out]

    def _draw_prop(self, d, cam: _Cam, p: Prop, al: float, old: Prop | None, t: float, lt: float) -> None:
        k = p.kind
        x = p.x * W
        s = max(0.4, min(1.8, p.size or 1.0))
        u = cam.s(1) * s * K
        A = int(255 * al)
        st = p.state
        sk = 1.0
        if old is not None and old.state != st:
            sk = _ease(lt / 1.2)  # transition progress into the new state
        prev_st = old.state if old is not None else st

        def C(c):
            return c + (A,)
        X, G = cam.p(x, GROUND)
        if k == "cross":
            hh = 160
            d.chord((X - 260 * u, G - hh * u, X + 260 * u, G + hh * u), 180, 360, fill=C((34, 34, 40)))
            top = G - hh * u
            glow = (sk if st == "glow" else (1 - sk if prev_st == "glow" else 0))
            if glow > 0.02:
                for rr, aa in ((420, 30), (300, 40), (190, 50)):
                    cy = top - 320 * u
                    d.ellipse((X - rr * u * glow, cy - rr * u * glow, X + rr * u * glow, cy + rr * u * glow),
                              fill=GOLD + (int(aa * al),))
            d.rectangle((X - 14 * u, top - 520 * u, X + 14 * u, top + 6 * u), fill=C((214, 210, 200)))
            d.rectangle((X - 130 * u, top - 420 * u, X + 130 * u, top - 392 * u), fill=C((214, 210, 200)))
        elif k == "tomb":
            d.chord((X - 230 * u, G - 300 * u, X + 230 * u, G + 300 * u), 180, 360, fill=C((52, 52, 58)), outline=C((150, 150, 150)), width=int(3 * u))
            d.ellipse((X - 70 * u, G - 170 * u, X + 70 * u, G + 10 * u), fill=C((6, 6, 8)))
            open_k = sk if st == "open" else (1 - sk if prev_st == "open" else 0)
            if open_k > 0:
                for rr, aa in ((160, 40), (90, 70)):
                    d.ellipse((X - rr * u, G - 90 * u - rr * u, X + rr * u, G - 90 * u + rr * u), fill=GOLD + (int(aa * al * open_k),))
            sx = X + 190 * u * open_k
            d.ellipse((sx - 90 * u, G - 180 * u, sx + 90 * u, G), fill=C((96, 96, 100)), outline=C((200, 200, 196)), width=int(3 * u))
        elif k == "house":
            broken = st == "broken"
            w_, h_ = 240 * u, 170 * u
            ang = 0.4 * sk if broken else 0
            def R(px, py):
                c, sn = math.cos(ang), math.sin(ang)
                return X + px * c - py * sn, G + px * sn + py * c
            body = [R(-w_ / 2, 0), R(w_ / 2, 0), R(w_ / 2, -h_), R(-w_ / 2, -h_)]
            roof = [R(-w_ / 2 - 20 * u, -h_), R(w_ / 2 + 20 * u, -h_), R(0, -h_ - 120 * u)]
            d.polygon(body, fill=C((44, 44, 48)), outline=C(WHITE), width=int(4 * u))
            d.polygon(roof, fill=C((44, 44, 48)), outline=C(WHITE), width=int(4 * u))
            d.polygon([R(-20 * u, 0), R(20 * u, 0), R(20 * u, -75 * u), R(-20 * u, -75 * u)], outline=C(WHITE), width=int(3 * u))
            lit = st not in ("dark", "broken")
            d.polygon([R(45 * u, -90 * u), R(85 * u, -90 * u), R(85 * u, -130 * u), R(45 * u, -130 * u)],
                      fill=(GOLD + (A,)) if lit else C((70, 70, 70)))
        elif k == "tree":
            dark = st == "dark"
            trunk = 300 * u
            sway = math.sin(t * 1.8 + x) * 0.03
            tx = X + math.sin(sway) * trunk
            d.line((X, G, tx, G - trunk), fill=C(WHITE), width=int(14 * u))
            for bx in (-0.5, -0.2, 0.2, 0.5):
                d.line((X + (tx - X) * 0.7, G - trunk * 0.72, tx + bx * 90 * u, G - trunk - 10 * u), fill=C(WHITE), width=int(5 * u))
            if not dark:
                rnd = random.Random(int(x))
                for _ in range(10):
                    ox, oy, r = rnd.uniform(-110, 110) * u, rnd.uniform(-90, 60) * u, rnd.uniform(46, 76) * u
                    d.ellipse((tx + ox - r - 5 * u, G - trunk - 40 * u + oy - r - 5 * u, tx + ox + r + 5 * u, G - trunk - 40 * u + oy + r + 5 * u),
                              fill=C((66, 66, 66)))
                rnd = random.Random(int(x))
                for _ in range(10):
                    ox, oy, r = rnd.uniform(-110, 110) * u, rnd.uniform(-90, 60) * u, rnd.uniform(46, 76) * u
                    d.ellipse((tx + ox - r, G - trunk - 40 * u + oy - r, tx + ox + r, G - trunk - 40 * u + oy + r), fill=C((150, 150, 146)))
        elif k == "well":
            d.rectangle((X - 80 * u, G - 90 * u, X + 80 * u, G), fill=C((60, 60, 64)), outline=C(WHITE), width=int(4 * u))
            for yy in (30, 60):
                d.line((X - 80 * u, G - yy * u, X + 80 * u, G - yy * u), fill=C((120, 120, 120)), width=int(2 * u))
            d.line((X - 70 * u, G - 90 * u, X - 70 * u, G - 230 * u), fill=C(WHITE), width=int(6 * u))
            d.line((X + 70 * u, G - 90 * u, X + 70 * u, G - 230 * u), fill=C(WHITE), width=int(6 * u))
            d.polygon([(X - 100 * u, G - 230 * u), (X + 100 * u, G - 230 * u), (X, G - 290 * u)], fill=C((44, 44, 48)), outline=C(WHITE))
        elif k == "door":
            dw, dh = 130 * u, 260 * u
            open_k = sk if st == "open" else (1 - sk if prev_st == "open" else 0)
            if open_k > 0:
                for rr, aa in ((340, 30), (220, 50)):
                    d.ellipse((X - rr * u, G - dh / 2 - rr * u, X + rr * u, G - dh / 2 + rr * u), fill=GOLD + (int(aa * al * open_k),))
                d.rectangle((X - dw / 2, G - dh, X + dw / 2, G), fill=(255, 230, 170, int(A * open_k)))
            d.rectangle((X - dw / 2 - 12 * u, G - dh - 12 * u, X + dw / 2 + 12 * u, G), outline=C(WHITE), width=int(6 * u))
            leaf = dw * (1 - 0.85 * open_k)
            d.rectangle((X - dw / 2, G - dh, X - dw / 2 + leaf, G), fill=C((70, 52, 40)), outline=C((200, 190, 170)), width=int(3 * u))
            d.ellipse((X - dw / 2 + leaf - 18 * u, G - dh / 2 - 6 * u, X - dw / 2 + leaf - 6 * u, G - dh / 2 + 6 * u), fill=C(GOLD))
        elif k == "table":
            d.rectangle((X - 150 * u, G - 110 * u, X + 150 * u, G - 96 * u), fill=C(WHITE))
            for lx in (-130, 130):
                d.line((X + lx * u, G - 96 * u, X + lx * u, G), fill=C(WHITE), width=int(6 * u))
            d.ellipse((X - 80 * u, G - 140 * u, X - 20 * u, G - 110 * u), fill=C((196, 150, 90)))
            d.polygon([(X + 40 * u, G - 160 * u), (X + 76 * u, G - 160 * u), (X + 64 * u, G - 130 * u), (X + 52 * u, G - 130 * u)], fill=C((150, 40, 50)))
            d.line((X + 58 * u, G - 130 * u, X + 58 * u, G - 110 * u), fill=C(WHITE), width=int(4 * u))
        elif k == "rock":
            d.polygon([(X - 200 * u, G), (X - 170 * u, G - 120 * u), (X - 60 * u, G - 190 * u), (X + 90 * u, G - 170 * u),
                       (X + 190 * u, G - 80 * u), (X + 210 * u, G)], fill=C((70, 70, 76)), outline=C(WHITE), width=int(4 * u))
        elif k in ("sheep", "pig"):
            bob = math.sin(t * 2 + x) * 3 * u
            if k == "sheep":
                for dx, dy, r in ((-30, -50, 30), (0, -60, 34), (30, -50, 30), (0, -38, 28), (-18, -40, 26), (18, -40, 26)):
                    d.ellipse((X + dx * u - r * u, G + dy * u - r * u + bob, X + dx * u + r * u, G + dy * u + r * u + bob), fill=C((226, 226, 220)))
                d.ellipse((X - 78 * u, G - 82 * u + bob, X - 46 * u, G - 46 * u + bob), fill=C((60, 60, 64)))
                for lx in (-24, 24):
                    d.line((X + lx * u, G - 24 * u, X + lx * u, G), fill=C((60, 60, 64)), width=int(6 * u))
            else:
                d.ellipse((X - 70 * u, G - 90 * u + bob, X + 60 * u, G - 20 * u + bob), fill=C((200, 160, 160)))
                d.ellipse((X - 100 * u, G - 80 * u + bob, X - 50 * u, G - 36 * u + bob), fill=C((200, 160, 160)))
                d.ellipse((X - 108 * u, G - 66 * u + bob, X - 90 * u, G - 48 * u + bob), fill=C((170, 120, 120)))
                for lx in (-40, 30):
                    d.line((X + lx * u, G - 30 * u, X + lx * u, G), fill=C((170, 120, 120)), width=int(8 * u))
        elif k == "lamp":
            d.line((X, G, X, G - 200 * u), fill=C(WHITE), width=int(6 * u))
            d.line((X - 50 * u, G, X + 50 * u, G), fill=C(WHITE), width=int(6 * u))
            d.ellipse((X - 40 * u, G - 220 * u, X + 40 * u, G - 196 * u), fill=C((90, 80, 70)), outline=C(WHITE), width=int(2 * u))
            lit = 0.0 if st == "dark" else 1.0
            if old is not None and old.state != st:
                lit = sk if st != "dark" else 1 - sk
            if lit > 0.02:
                fl = 1 + 0.08 * math.sin(t * 17)
                for rr, aa in ((220, 30), (120, 55)):
                    d.ellipse((X + 40 * u - rr * u * lit, G - 240 * u - rr * u * lit, X + 40 * u + rr * u * lit, G - 240 * u + rr * u * lit),
                              fill=GOLD + (int(aa * al),))
                d.polygon([(X + 30 * u, G - 222 * u), (X + 50 * u, G - 222 * u), (X + 40 * u, G - (222 + 40 * fl * lit) * u)], fill=(255, 226, 150, A))
        elif k == "boat":
            rock = math.sin(t * 1.6) * 6 * u
            d.polygon([(X - 200 * u, G - 70 * u + rock), (X + 200 * u, G - 70 * u - rock), (X + 150 * u, G + 10 * u), (X - 150 * u, G + 10 * u)],
                      fill=C((70, 52, 40)), outline=C(WHITE), width=int(4 * u))
            d.line((X, G - 70 * u, X, G - 400 * u), fill=C(WHITE), width=int(6 * u))
            d.polygon([(X + 8 * u, G - 390 * u), (X + 8 * u, G - 110 * u), (X + 170 * u, G - 120 * u)], fill=C((180, 176, 166)))
        elif k == "fire":
            fl = math.sin(t * 13 + x) * 0.15
            for rr, aa in ((260, 30), (150, 50)):
                d.ellipse((X - rr * u, G - 60 * u - rr * u, X + rr * u, G - 60 * u + rr * u), fill=(255, 160, 80, int(aa * al)))
            for dx in (-30, 0, 30):
                hgt = (90 + 40 * math.sin(t * 9 + dx)) * (1 + fl)
                d.polygon([(X + (dx - 24) * u, G - 10 * u), (X + (dx + 24) * u, G - 10 * u), (X + dx * u, G - hgt * u)], fill=(255, 190, 90, A))
            d.line((X - 60 * u, G - 6 * u, X + 60 * u, G - 14 * u), fill=C((120, 90, 60)), width=int(10 * u))
        elif k == "coins":
            rnd = random.Random(7)
            for _ in range(18):
                cx, cy = X + rnd.uniform(-90, 90) * u, G - rnd.uniform(4, 60) * u
                d.ellipse((cx - 14 * u, cy - 9 * u, cx + 14 * u, cy + 9 * u), fill=C(GOLD), outline=C((150, 110, 40)))
        elif k == "star":
            sx, sy = cam.p(x, 300)
            tw = 1 + 0.1 * math.sin(t * 3)
            for rr, aa in ((160, 30), (90, 60)):
                d.ellipse((sx - rr * u * tw, sy - rr * u * tw, sx + rr * u * tw, sy + rr * u * tw), fill=(255, 240, 200, int(aa * al)))
            for ang in range(0, 360, 45):
                r = math.radians(ang)
                ln = (120 if ang % 90 == 0 else 60) * u * tw
                d.line((sx, sy, sx + math.cos(r) * ln, sy + math.sin(r) * ln), fill=(255, 244, 210, A), width=int(4 * u))
        elif k == "gate":
            gw = 140 * u
            for side in (-1, 1):
                px = X + side * gw
                d.rectangle((px - 22 * u, G - 330 * u, px + 22 * u, G), fill=C((60, 60, 66)), outline=C(WHITE), width=int(3 * u))
            d.arc((X - gw, G - 420 * u, X + gw, G - 240 * u), 180, 360, fill=C(WHITE), width=int(8 * u))
        elif k == "signpost":
            d.line((X, G, X, G - 300 * u), fill=C((170, 140, 100)), width=int(10 * u))
            d.polygon([(X - 10 * u, G - 290 * u), (X + 150 * u, G - 290 * u), (X + 180 * u, G - 260 * u), (X + 150 * u, G - 230 * u),
                       (X - 10 * u, G - 230 * u)], fill=C((120, 96, 70)), outline=C(WHITE))
        elif k == "idol":
            fall = sk if st == "broken" else 0
            d.rectangle((X - 70 * u, G - 80 * u, X + 70 * u, G), fill=C((60, 60, 66)), outline=C(WHITE), width=int(3 * u))
            ang = fall * 1.5
            def R(px, py):
                c, sn = math.cos(ang), math.sin(ang)
                ox, oy = X + 50 * u, G - 80 * u
                return ox + (px - 50 * u) * c - py * sn, oy + (px - 50 * u) * sn + py * c
            body = [R(-40 * u, 0), R(40 * u, 0), R(30 * u, -180 * u), R(-30 * u, -180 * u)]
            d.polygon(body, fill=C((180, 150, 60)), outline=C(GOLD))
            hx, hy = R(0, -215 * u)
            d.ellipse((hx - 34 * u, hy - 34 * u, hx + 34 * u, hy + 34 * u), fill=C((180, 150, 60)))
        elif k == "crown":
            d.rectangle((X - 60 * u, G - 50 * u, X + 60 * u, G), fill=C((120, 40, 50)))
            d.polygon([(X - 44 * u, G - 50 * u), (X - 44 * u, G - 110 * u), (X - 22 * u, G - 80 * u), (X, G - 120 * u), (X + 22 * u, G - 80 * u),
                       (X + 44 * u, G - 110 * u), (X + 44 * u, G - 50 * u)], fill=C(GOLD))
        elif k == "ladder":
            hh = 760 * u
            for side in (-50, 50):
                d.line((X + side * u, G, X + side * u + 30 * u, G - hh), fill=C((170, 140, 100)), width=int(8 * u))
            for r in range(1, 16):
                yy = G - hh * r / 16
                xo = 30 * u * r / 16
                d.line((X - 50 * u + xo, yy, X + 50 * u + xo, yy), fill=C((170, 140, 100)), width=int(5 * u))
        elif k == "pit":
            d.rectangle((X - 110 * u, G - 2 * u, X + 110 * u, G + 360 * u), fill=C((4, 4, 6)))
            d.line((X - 110 * u, G, X - 110 * u, G + 360 * u), fill=C((90, 90, 90)), width=int(4 * u))
            d.line((X + 110 * u, G, X + 110 * u, G + 360 * u), fill=C((90, 90, 90)), width=int(4 * u))
        elif k == "plant":
            dark = st == "dark"
            hgt = 80 + 240 * min(1.0, s / 1.6)
            col = (130, 130, 120) if dark else (200, 230, 180)
            droop = 0.9 if dark else math.sin(t * 1.5 + x) * 0.05
            prev = (X, G)
            for k2 in range(1, 11):
                f2 = k2 / 10
                ang = droop * f2 * f2
                px, py = X + math.sin(ang) * hgt * f2 * cam.s(1), G - math.cos(ang) * hgt * f2 * cam.s(1)
                d.line((prev, (px, py)), fill=C(col), width=int(5 * cam.s(1)))
                if k2 % 3 == 0:
                    for sd in (-1, 1):
                        d.ellipse((px + sd * 30 * cam.s(1) - 14 * cam.s(1), py - 8 * cam.s(1), px + sd * 30 * cam.s(1) + 14 * cam.s(1), py + 8 * cam.s(1)), fill=C(col))
                prev = (px, py)

    # ------------------------------------------------------------ sky & ground
    def _sky_mix(self, t: float) -> tuple[str, str, float]:
        i = self._beat_at(t)
        cur = self.beats[i].sky if self.beats[i].sky in SKIES else "night"
        if i == 0:
            return cur, cur, 1.0
        prev = self.beats[i - 1].sky if self.beats[i - 1].sky in SKIES else "night"
        cut = self.beats[i].setting != self.beats[i - 1].setting
        k = 1.0 if cut else _ease((t - self.t[i].start) / 1.4)
        return prev, cur, k

    def _background(self, t: float, cam: _Cam) -> Image.Image:
        prev, cur, k = self._sky_mix(t)
        sky = self.skies[cur] if k >= 1 or prev == cur else Image.blend(self.skies[prev], self.skies[cur], k)
        frame = sky.convert("RGBA")
        d = ImageDraw.Draw(frame, "RGBA")
        amt = lambda kind, table: _lerp(table.get(prev, 0), table.get(cur, 0), k)
        star_a = amt(None, {"night": 1.0, "dark": 0.45, "dawn": 0.25})
        for x, y, r, ph in self.stars:
            a = star_a * (0.45 + 0.4 * math.sin(t * 1.5 + ph))
            if a > 0.03:
                d.ellipse((x - r, y - r, x + r, y + r), fill=(230, 230, 225, int(255 * a)))
        moon = amt(None, {"night": 1.0, "rain": 0.0})
        if moon > 0.02:
            mx, my = 880, 300
            g = Image.new("RGBA", self.glow.size, (240, 240, 230, 0))
            g.putalpha(self.glow.point(lambda v: int(v * 0.3 * moon)))
            frame.alpha_composite(g, (mx - self.glow.width // 2, my - self.glow.height // 2))
            d.ellipse((mx - 34, my - 34, mx + 34, my + 34), fill=(245, 245, 238, int(255 * moon)))
        dawn = amt(None, {"dawn": 1.0})
        if dawn > 0.02:
            sy = GROUND - 40 - 200 * dawn
            g = Image.new("RGBA", (640, 640), GOLD + (0,))
            g.putalpha(self.glow.resize((640, 640)).point(lambda v: int(v * 0.6 * dawn)))
            sx = int(W * 0.8)
            frame.alpha_composite(g, (sx - 320, int(sy) - 320))
            d.ellipse((sx - 50, sy - 50, sx + 50, sy + 50), fill=GOLD + (int(255 * dawn),))
        storm = amt(None, {"storm": 1.0})
        if storm > 0.5 or "flash" in self.beats[self._beat_at(t)].effects:
            i = self._beat_at(t)
            lt = t - self.t[i].start
            flash = "flash" in self.beats[i].effects and lt < 0.25
            if flash or any(0 < (t + ft) % 5.5 < 0.1 for ft in (0.0, 2.3)):
                d.rectangle((0, 0, W, GROUND), fill=(255, 255, 255, 70))
        # setting silhouettes (scroll on track beats, mild parallax on zoom)
        i = self._beat_at(t)
        setting = self.beats[i].setting if self.beats[i].setting in SETTINGS else "plain"
        layer = self.sets[setting]
        off = int(self._scroll(t) * 0.6) % W
        crop = layer.crop((off, 0, off + W, H))
        zp = 1 + (cam.z - 1) * 0.5
        if zp > 1.01:
            cw, ch = W / zp, H / zp
            ax = W / 2 + (cam.cx - W / 2) * 0.5
            x0 = min(max(ax - cw / 2, 0), W - cw)
            y0 = ANCHOR_Y - ch * (ANCHOR_Y / H)
            box = (x0, y0, x0 + cw, y0 + ch)
            crop = crop.resize((W, H), Image.BILINEAR, box=box)
        frame.alpha_composite(crop)
        return frame

    def _ground(self, d, cam: _Cam, t: float, setting: str) -> None:
        if setting == "sea":
            pts = []
            for xx in range(-40, W + 60, 20):
                wx = (xx - W / 2) / cam.z + cam.cx
                pts.append(cam.p(wx, GROUND + 6 * math.sin(wx / 50 + t * 2.4)))
            d.line(pts, fill=(170, 190, 220, 220), width=int(cam.s(3)))
            return
        y0 = cam.p(0, GROUND)[1]
        d.line((0, y0, W * SS, y0), fill=WHITE + (230,), width=int(cam.s(3)))
        off = self._scroll(t)
        x0 = (0 - W / 2 - cam.sx) / cam.z + cam.cx
        x1 = (W - W / 2 - cam.sx) / cam.z + cam.cx
        step = 18
        start = math.floor((x0 + off) / step) * step
        xx = start
        while xx < x1 + off + step:
            h = 10 if int(xx / step) % 3 else 16
            px = cam.p(xx - off, GROUND)[0]
            d.line((px, y0, px, y0 - cam.s(h)), fill=WHITE + (130,), width=int(cam.s(2)))
            xx += step

    def _effects(self, d, cam: _Cam, t: float, actors: list[dict]) -> None:
        i = self._beat_at(t)
        b = self.beats[i]
        lt = t - self.t[i].start
        fade = _ease(lt / 0.8)
        focus = next((s for s in actors if s["a"].id in (b.light_on, b.focus) and s["a"].id), None)
        fx = focus["x"] if focus else W / 2
        fy = GROUND - FIG * 0.6
        if "sparkles" in b.effects:
            for k, (u, v, sp, ph) in enumerate(self.motes[:40]):
                ang = ph + t * 0.6 * sp
                rr = 60 + 160 * u
                px, py = cam.p(fx + math.cos(ang) * rr, fy + math.sin(ang) * rr * 0.8 - (t * 30 * sp) % 120)
                a = fade * (0.5 + 0.5 * math.sin(t * 5 + ph))
                r = cam.s(3 + 4 * v)
                d.line((px - r * 2, py, px + r * 2, py), fill=(255, 236, 180, int(220 * a)), width=int(cam.s(2)))
                d.line((px, py - r * 2, px, py + r * 2), fill=(255, 236, 180, int(220 * a)), width=int(cam.s(2)))
        if "hearts" in b.effects:
            for k, (u, v, sp, ph) in enumerate(self.motes[40:56]):
                yy = (lt * 70 * sp + v * 400) % 420
                px, py = cam.p(fx + (u - 0.5) * 300 + math.sin(t * 2 + ph) * 20, fy - 60 - yy)
                a = fade * (1 - yy / 420)
                d.polygon(_heart_poly(px, py, cam.s(14 + 8 * v)), fill=(255, 140, 140, int(220 * a)))
        if "light_rain" in b.effects:
            for u, v, sp, ph in self.motes:
                yy = (v * GROUND + t * 90 * sp) % GROUND
                px, py = cam.p(u * W + math.sin(t + ph) * 20, yy)
                r = cam.s(2.5 * sp)
                d.ellipse((px - r, py - r, px + r, py + r), fill=(255, 226, 160, int(200 * fade * (0.5 + 0.5 * math.sin(t * 3 + ph)))))

    def _overlay_light(self, frame: Image.Image, cam: _Cam, t: float, actors: list[dict]) -> None:
        i = self._beat_at(t)
        b = self.beats[i]
        lt = t - self.t[i].start

        def beam_for(bi):
            bb = self.beats[bi]
            return next((s for s in self._actors_at(self.t[bi].start + 0.01) if s["a"].id == bb.light_on), None) if bb.light_on else None
        tgt = next((s for s in actors if b.light_on and s["a"].id == b.light_on), None)
        a = _ease(lt / 1.0) if tgt else 0.0
        if not tgt and i > 0 and self.beats[i - 1].light_on and lt < 0.8:
            tgt = next((s for s in actors if s["a"].id == self.beats[i - 1].light_on), None)
            a = 1 - _ease(lt / 0.8)
        if tgt and a > 0.02:
            sx, _ = cam.screen(tgt["x"], GROUND)
            gy = cam.screen(0, GROUND)[1]
            beam = self.beam.resize((int(520 * cam.z), int(gy + 40))) if cam.z != 1 or gy != GROUND else self.beam
            m = beam.point(lambda v: int(v * a))
            layer = Image.new("RGBA", beam.size, (255, 230, 170, 0))
            layer.putalpha(m)
            frame.alpha_composite(layer, (int(sx - beam.width / 2), 0))
            d = ImageDraw.Draw(frame, "RGBA")
            for u, v, sp, ph in self.motes[:30]:  # dust in the light
                yy = (v * gy - t * 40 * sp) % gy
                half = (60 + 170 * yy / gy) * cam.z * 0.8
                px = sx + (u - 0.5) * 2 * half
                r = 1.5 + sp
                d.ellipse((px - r, yy - r, px + r, yy + r), fill=(255, 244, 210, int(180 * a * (0.5 + 0.5 * math.sin(t * 2 + ph)))))
        if "rays" in b.effects:
            cx = tgt["x"] if tgt else (next((p.x * W for p in b.props if p.kind in ("cross", "tomb")), W / 2))
            px, py = cam.screen(cx, GROUND - FIG * 1.3)
            layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            dd = ImageDraw.Draw(layer)
            ra = _ease(lt / 1.0)
            for k in range(14):
                ang = t * 0.15 + k * math.pi / 7
                a1, a2 = ang - 0.07, ang + 0.07
                L = 1400
                dd.polygon([(px, py), (px + math.cos(a1) * L, py + math.sin(a1) * L), (px + math.cos(a2) * L, py + math.sin(a2) * L)],
                           fill=(255, 226, 160, int(34 * ra)))
            frame.alpha_composite(layer.filter(ImageFilter.GaussianBlur(6)))

    def _rain(self, frame, t: float) -> None:
        prev, cur, k = self._sky_mix(t)
        amt = _lerp({"storm": 1.0, "rain": 0.6}.get(prev, 0), {"storm": 1.0, "rain": 0.6}.get(cur, 0), k)
        if amt < 0.02:
            return
        d = ImageDraw.Draw(frame, "RGBA")
        n = int(len(self.rain) * amt)
        slant = 0.25 + 0.35 * (1 if cur == "storm" else 0)
        for x, y, sp in self.rain[:n]:
            yy = (y + t * 1500 * sp) % (GROUND + 60) - 60
            xx = x - yy * slant * 0.3
            d.line((xx, yy, xx - 40 * slant, yy + 46), fill=(200, 205, 215, int(110 * amt)), width=2)

    # ------------------------------------------------------------ text
    def _ui(self, frame: Image.Image, t: float, cam: _Cam, actors: list[dict]) -> None:
        d = ImageDraw.Draw(frame, "RGBA")
        i = self._beat_at(t)
        lt = t - self.t[i].start
        # name tags and speech bubbles
        for s in actors:
            a: Actor = s["a"]
            pts = _fk(s["pose"], s["f"])
            hx, hy = cam.screen(s["x"] + pts["head"][0] * FIG * s["scale"], GROUND + pts["head"][1] * FIG * s["scale"])
            top = hy - R_HEAD * FIG * s["scale"] * cam.z
            if a.label and s["a"] in [x["a"] for x in actors] and a.id in self.plan[i] and lt < 3.2:
                la = s["alpha"] * (1 - _ease((lt - 2.6) / 0.6))
                txt = _spaced(a.label)
                tw = d.textlength(txt, font=self.f_label)
                d.text((hx - tw / 2, top - 58), txt, font=self.f_label, fill=(200, 200, 196, int(255 * la)))
                d.line((hx, top - 20, hx, top - 8), fill=(200, 200, 196, int(200 * la)), width=2)
            if a.says and a.id in self.plan[i] and 0.4 < lt:
                ba = _ease((lt - 0.4) / 0.3) * s["alpha"]
                lines = _wrap(d, a.says.upper(), self.f_bubble, 330)
                bw = max(d.textlength(ln, font=self.f_bubble) for ln in lines) + 44
                bh = len(lines) * 38 + 28
                bx = min(max(hx - bw / 2 + s["f"] * 60, 30), W - bw - 30)
                by = top - 90 - bh
                d.rounded_rectangle((bx, by, bx + bw, by + bh), radius=22, fill=(245, 245, 240, int(240 * ba)))
                tx = min(max(hx + s["f"] * 20, bx + 30), bx + bw - 30)
                d.polygon([(tx - 14, by + bh - 2), (tx + 14, by + bh - 2), (hx + s["f"] * 8, top - 22)], fill=(245, 245, 240, int(240 * ba)))
                yy = by + 14
                for ln in lines:
                    d.text((bx + (bw - d.textlength(ln, font=self.f_bubble)) / 2, yy), ln, font=self.f_bubble, fill=(20, 20, 24, int(255 * ba)))
                    yy += 38
        # prop labels
        for p, al, old, _i, _lt in self._props_at(t):
            if p.label:
                X, Y = cam.screen(p.x * W, GROUND)
                hgt = {"idol": 330, "signpost": 330, "gate": 460, "cross": 720, "ladder": 800, "house": 340, "door": 320}.get(p.kind, 260)
                txt = _spaced(p.label)
                f = self.f_prop
                tw = d.textlength(txt, font=f)
                ty = Y - hgt * p.size * cam.z
                if p.kind == "signpost":
                    d.text((X + 70 * p.size * cam.z - tw / 2, Y - 275 * p.size * cam.z), txt, font=f, fill=(250, 240, 220, int(255 * al)),
                           stroke_width=3, stroke_fill=(60, 44, 30))
                else:
                    d.text((X - tw / 2, ty), txt, font=f, fill=GOLD + (int(255 * al),), stroke_width=4, stroke_fill=BG)

    def _captions(self, d, t: float, idx: int) -> None:
        words = self.t[idx].words
        if not words or t < words[0].start or t > words[-1].end + 0.3:
            return
        cur = next((k for k, w in enumerate(words) if w.start <= t < w.end), len(words) - 1)
        c0 = (cur // 3) * 3
        chunk = words[c0:c0 + 3]
        f = self.f_cap
        texts = [w.text.upper() for w in chunk]
        space = d.textlength(" ", font=f)
        lines, line, lw = [], [], 0.0
        for k, tx in enumerate(texts):
            w = d.textlength(tx, font=f)
            if line and lw + space + w > W - 200:
                lines.append(line)
                line, lw = [], 0.0
            lw += (space if line else 0) + w
            line.append(k)
        lines.append(line)
        y = 420 if len(lines) == 1 else 390
        for ln in lines:
            total = sum(d.textlength(texts[k], font=f) for k in ln) + space * (len(ln) - 1)
            x = (W - total) / 2
            for k in ln:
                hot = c0 + k == cur
                d.text((x, y), texts[k], font=f, fill=GOLD if hot else WHITE, stroke_width=7, stroke_fill=BG)
                x += d.textlength(texts[k], font=f) + space
            y += int(f.size * 1.25)

    def _end_card(self, frame: Image.Image, a: float) -> None:
        if a <= 0.01:
            return
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        mlines = _wrap(d, self.s.moral.upper(), self.f_moral, W - 200)
        verse = "“" + self.s.verse_text.strip().strip('"“”') + "”"
        vlines = _wrap(d, verse, self.f_verse, W - 220)
        mh, vh = len(mlines) * 66, len(vlines) * 50
        top = 300
        d.rounded_rectangle((60, top - 50, W - 60, top + mh + vh + 150), radius=30, fill=(8, 8, 10, 220),
                            outline=(90, 84, 70, 255), width=2)
        y = top
        for ln in mlines:
            d.text(((W - d.textlength(ln, font=self.f_moral)) / 2, y), ln, font=self.f_moral, fill=GOLD + (255,))
            y += 66
        y += 30
        for ln in vlines:
            d.text(((W - d.textlength(ln, font=self.f_verse)) / 2, y), ln, font=self.f_verse, fill=WHITE + (255,))
            y += 50
        ref = _spaced(self.s.verse_reference)
        d.text(((W - d.textlength(ref, font=self.f_ref)) / 2, y + 18), ref, font=self.f_ref, fill=(170, 170, 160, 255))
        if a < 0.999:
            layer.putalpha(layer.getchannel("A").point(lambda v: int(v * a)))
        frame.alpha_composite(layer)

    def _title(self, frame: Image.Image, a: float, size: int = 84, y0: int = 560) -> None:
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        f = _font(size, SANS)
        lines = _wrap(d, self.s.thumbnail_text.upper(), f, W - 120)
        y = y0 - len(lines) * size * 0.6
        for k, ln in enumerate(lines):
            d.text(((W - d.textlength(ln, font=f)) / 2, y), ln, font=f,
                   fill=GOLD if k == len(lines) - 1 else WHITE, stroke_width=8, stroke_fill=BG)
            y += int(size * 1.18)
        if a < 0.999:
            layer.putalpha(layer.getchannel("A").point(lambda v: int(v * max(0.0, a))))
        frame.alpha_composite(layer)

    # ------------------------------------------------------------ frame
    def frame(self, t: float, captions: bool = True) -> Image.Image:
        i = self._beat_at(t)
        cam = self._camera(t)
        frame = self._background(t, cam)
        actors = self._actors_at(t)
        self._overlay_light(frame, cam, t, actors)
        hi = Image.new("RGBA", (W * SS, H * SS), (0, 0, 0, 0))
        d = ImageDraw.Draw(hi)
        setting = self.beats[i].setting
        for p, al, old, _i, lt in self._props_at(t):
            if al > 0.01:
                self._draw_prop(d, cam, p, al, old, t, lt)
        self._ground(d, cam, t, setting)
        for s in actors:
            self._draw_actor(d, cam, s, t, i, None)
        self._effects(d, cam, t, actors)
        frame.alpha_composite(hi.reduce(SS))
        self._rain(frame, t)
        frame.alpha_composite(self.vignette)
        if captions:
            self._ui(frame, t, cam, actors)
        d1 = ImageDraw.Draw(frame)
        last = len(self.t) - 1
        if captions:
            if i == last:
                self._end_card(frame, _ease((t - self.t[last].start - 0.3) / 0.8))
            if t < TITLE_HOLD:
                self._title(frame, 1.0 if t < TITLE_HOLD - 0.4 else (TITLE_HOLD - t) / 0.4)
            elif i != last:
                self._captions(d1, t, i)
        brand = _spaced(self.channel)
        d1.text(((W - d1.textlength(brand, font=self.f_brand)) / 2, 150), brand, font=self.f_brand, fill=(130, 130, 124))
        ref = self._ref_text
        d1.text(((W - d1.textlength(ref, font=self.f_ref)) / 2, 196), ref, font=self.f_ref, fill=(96, 96, 92))
        rgb = frame.convert("RGB")
        # scene cuts dip through black
        fade = 1.0
        if i > 0 and self.beats[i].setting != self.beats[i - 1].setting:
            fade = min(fade, _ease((t - self.t[i].start) / 0.35))
        if i + 1 < len(self.beats) and self.beats[i + 1].setting != self.beats[i].setting:
            fade = min(fade, _ease((self.t[i].end - t) / 0.25))
        fade = min(fade, _ease((self.duration - t) / 0.8))
        if fade < 0.999:
            rgb = Image.blend(Image.new("RGB", rgb.size, (0, 0, 0)), rgb, max(0.0, fade))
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

    def thumbnail(self, out: Path) -> Path:
        i = min(max(0, self.s.cover_beat), len(self.t) - 1)
        st = self.t[i]
        img = self.frame(st.start + (st.end - st.start) * 0.7, captions=False).convert("RGBA")
        self._title(img, 1.0, size=96, y0=560)
        img.convert("RGB").save(out, quality=92)
        return out
