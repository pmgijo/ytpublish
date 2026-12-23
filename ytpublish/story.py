"""Story mode: one mini-story told over moving footage, instead of a slide deck.

Differences from the slide format in render.py:
- the script is written from the full article, not just the RSS summary, and
  holds the answer back until near the end;
- the picture changes every couple of seconds and is real footage where possible;
- a vision check picks the best clip for each line and rejects ones that don't match;
- the only text on screen is the opening hook, the captions and a few big numbers.
"""
from __future__ import annotations

import base64
import io
import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile as sf
from PIL import Image, ImageDraw, ImageFilter
from pydantic import BaseModel, Field

from . import audio_fx, footage
from .render import CAPTION_YELLOW, THEMES, _font
from .voice import _kokoro_tts, _word_times

W, H, FPS = 1080, 1920, 30
SR = audio_fx.SR
LINE_GAP = 0.10       # silence between sentences
REVEAL_GAP = 0.45     # a held breath before the payoff
HOOK_SECONDS = 2.6    # how long the opening text stays up
PUNCH_SECONDS = 1.7
CAPTION_Y = 1240      # clear of the Shorts title and buttons


# ---------- script ----------
class Shot(BaseModel):
    show: str = Field(description="What the viewer should see, concretely, e.g. 'a tardigrade walking under a microscope'")
    searches: list[str] = Field(description="2-3 different searches, 1-4 words each, for a video archive (NASA, Wikimedia Commons, stock footage). Most specific first, last one broad and sure to exist.")


class Line(BaseModel):
    say: str = Field(description="One spoken sentence, at most 14 words")
    shots: list[Shot] = Field(description="1 shot for a short sentence, 2 for a sentence over 7 words")
    punch: str = Field(description="Optional: a number or 1-2 words from this sentence to flash up huge, e.g. '28 DAYS'. Empty for most lines; at most 3 in the video.")
    reveal: bool = Field(description="True for exactly one line: the one that delivers the answer or twist")


class StoryScript(BaseModel):
    question: str = Field(description="The single question that keeps the viewer watching")
    hook_text: str = Field(description="3-6 words shown big over the opening shot")
    lines: list[Line] = Field(description="8-11 lines")
    title: str = Field(description="YouTube title, max 60 characters, true and specific, ends with #Shorts")
    description: str = Field(description="2-3 sentence summary, then 'Sources:' with outlet names and links")
    tags: list[str]
    sources: list[str]


WRITER = """You write 30-second true stories for a YouTube Shorts channel about astonishing things in
science, space, nature and technology. You are a storyteller, not a newsreader.

Shape of every story:
1. Hook (first line, at most 12 words). Drop the viewer into the strangest concrete moment or
   claim. Something they can picture. Never "scientists say", "a new study" or a greeting.
2. Open one question in the viewer's mind and do not answer it yet.
3. Escalate: each line raises the stakes or complicates things, joined by "but" or "so" logic,
   never a list of "and then" facts.
4. Reveal: the answer or twist arrives at about three quarters of the way through. Mark that line.
5. Last line: a short thought that makes the opening land differently, so a replay feels natural.
   No call to follow, no "why it matters", no summary.

Language: how a brilliant friend would tell it out loud. Short sentences, active verbs, concrete
nouns, everyday words. Give jargon a plain name. One number at a time, and only numbers that amaze.
70 to 90 words in total.

Truth, which outranks drama:
- Use only facts in the source. Never invent numbers, quotes, motives or outcomes.
- Keep the source's caveats when leaving them out would mislead ("in a lab", "might", "if shielded").
- Comparisons are fine only if the source makes them or simple arithmetic proves them.
- Name the outlet, journal or institution once, naturally.

Pictures: for every shot describe something that really exists as footage or a photo in NASA's
archive, Wikimedia Commons or a stock library. No people's faces, no logos, no diagrams or charts."""

EDITOR = """You are the ruthless editor of the same channel. You get the source and a draft script.
Return an improved version in the same format.
- Check every sentence against the source. Fix or cut anything not supported, or that overstates it.
- If the first line would not stop a bored person scrolling, rewrite it.
- If the answer leaks before the reveal line, move it.
- Cut every word that isn't working. Remove anything that sounds like a press release.
- Vary the pictures: no two neighbouring shots alike, and the first shot must be the most striking."""


def write_story(source: str, model: str, effort: str) -> StoryScript:
    import anthropic

    client = anthropic.Anthropic()

    def ask(system: str, content: str) -> StoryScript:
        r = client.beta.messages.parse(
            model=model, max_tokens=16000, betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            output_config={"effort": effort}, system=system,
            messages=[{"role": "user", "content": content}], output_format=StoryScript)
        if r.stop_reason == "refusal" or r.parsed_output is None:
            raise RuntimeError(f"Story generation stopped: {r.stop_reason}")
        return r.parsed_output

    draft = ask(WRITER, f"Source:\n{source}")
    print("[story] draft: " + " ".join(l.say for l in draft.lines))
    return ask(WRITER + "\n\n" + EDITOR, f"Source:\n{source}\n\nDraft:\n{draft.model_dump_json(indent=1)}")


# ---------- footage choice ----------
class Pick(BaseModel):
    best: int = Field(description="Number of the best picture, or 0 if none is acceptable")
    reason: str = Field(description="A few words")


def choose_clip(shot: Shot, say: str, cands: list, model: str, loose: bool = False) -> tuple[int, str]:
    """Look at the candidate frames and pick one. -1 means nothing suitable."""
    import anthropic

    if not cands:
        return -1, "no candidates"
    content: list[dict] = []
    for i, c in enumerate(cands, 1):
        im = c.frame.copy()
        im.thumbnail((448, 448))
        buf = io.BytesIO()
        im.convert("RGB").save(buf, "JPEG", quality=80)
        content.append({"type": "text", "text": f"Picture {i} ({'video' if c.is_video else 'still photo'}; titled {c.title[:80]!r}):"})
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                    "data": base64.b64encode(buf.getvalue()).decode()}})
    content.append({"type": "text", "text": (
        f"Narration: {say!r}\nWanted picture: {shot.show!r}\n\n"
        "Pick the picture that best illustrates the narration when cropped to a tall phone screen. "
        + ("The exact picture isn't available, so choose one that suits this moment of the story in subject and mood "
           "and would not mislead. " if loose else
           "It must honestly show what is wanted or something closely related; never something unrelated. ") +
        "Reject pictures with recognisable faces, slides, charts, diagrams, on-screen text or logos, title cards, "
        "and dull or blurry frames. Prefer video over stills when both fit, then the most striking. "
        "Answer 0 if none is acceptable.")})
    r = anthropic.Anthropic().messages.parse(model=model, max_tokens=1000,
                                             messages=[{"role": "user", "content": content}], output_format=Pick)
    p = r.parsed_output
    return (p.best - 1, p.reason) if p and 0 <= p.best <= len(cands) else (-1, "no answer")


def gather_all(script: StoryScript, category: str) -> tuple[list, list[list]]:
    jobs = [(li, si, sh) for li, l in enumerate(script.lines) for si, sh in enumerate(l.shots)]

    def gather(job):
        li, si, sh = job
        try:
            return footage.candidates(sh.searches, category)
        except Exception as exc:
            print(f"[footage] {sh.searches}: {exc}")
            return []

    with ThreadPoolExecutor(4) as pool:
        return jobs, list(pool.map(gather, jobs))


def find_shots(script: StoryScript, category: str, model: str) -> list[list]:
    """For each line, one chosen footage candidate per shot (None if nothing fits)."""
    jobs, found = gather_all(script, category)
    used: set[tuple] = set()
    per_source: dict[str, int] = {}
    out: list[list] = [[None] * len(l.shots) for l in script.lines]
    for (li, si, sh), cands in zip(jobs, found):
        # The same video may be used twice at different moments, not more
        cands = [c for c in cands if c.key not in used and per_source.get(c.url, 0) < 2]
        try:
            k, why = choose_clip(sh, script.lines[li].say, cands, model)
        except Exception as exc:
            print(f"[footage] picker failed: {exc}")
            k, why = -1, "picker failed"
        if k >= 0:
            c = cands[k]
            out[li][si] = c
            used.add(c.key)
            per_source[c.url] = per_source.get(c.url, 0) + 1
            print(f"[footage] {sh.show!r} -> {'VIDEO' if c.is_video else 'photo'} {c.page} @{c.at:.0f}s ({why})")
        else:
            print(f"[footage] {sh.show!r} -> none of {len(cands)} ({why})")
    # Gaps: other moments of the videos already chosen, then anything else found for this story
    chosen = {c.url for row in out for c in row if c and c.url}
    for li, si, sh in jobs:
        if out[li][si] is not None:
            continue
        rest = {c.key: c for cs in found for c in cs if c.key not in used and per_source.get(c.url, 0) < 3}
        pool_ = sorted(rest.values(), key=lambda c: (c.url not in chosen, not c.is_video))[:18]
        try:
            k, why = choose_clip(sh, script.lines[li].say, pool_, model, loose=True)
        except Exception as exc:
            k, why = -1, f"picker failed: {exc}"
        if k >= 0:
            c = pool_[k]
            out[li][si] = c
            used.add(c.key)
            per_source[c.url] = per_source.get(c.url, 0) + 1
            print(f"[footage] gap {sh.show!r} -> {c.page} @{c.at:.0f}s ({why})")
    return out


# ---------- voice ----------
@dataclass
class LineTiming:
    start: float
    end: float
    words: list


def speak(lines: list[Line], workdir: Path, voice: str, speed: float) -> tuple[np.ndarray, list[LineTiming]]:
    workdir.mkdir(parents=True, exist_ok=True)
    parts, timings, t = [], [], 0.0
    for i, line in enumerate(lines):
        if line.reveal and i:
            parts.append(np.zeros(int(REVEAL_GAP * SR)))
            t += REVEAL_GAP
        raw, wav = workdir / f"line_{i}.wav", workdir / f"line_{i}_44k.wav"
        _kokoro_tts(line.say, raw, voice, speed)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), "-ar", str(SR), "-ac", "1", str(wav)], check=True)
        x, _ = sf.read(str(wav))
        loud = np.flatnonzero(np.abs(x) > 0.012)   # trim the model's silence so captions match the voice
        if len(loud):
            x = x[max(0, loud[0] - int(0.03 * SR)): loud[-1] + int(0.08 * SR)]
        d = len(x) / SR
        timings.append(LineTiming(t, t + d, _word_times(line.say, t, t + d)))
        parts += [x, np.zeros(int(LINE_GAP * SR))]
        t += d + LINE_GAP
    return np.concatenate(parts), timings


# ---------- sound ----------
def score(seconds: float, reveal_at: float) -> np.ndarray:
    """Quiet, tense bed: a low drone and a soft pulse that drop out just before the reveal, then open up."""
    n = int(seconds * SR)
    t = np.arange(n) / SR
    after = 1 / (1 + np.exp(-(t - reveal_at) * 6))
    drone = lambda ms: sum(np.sin(2 * np.pi * audio_fx.note(m) * t) + 0.4 * np.sin(2 * np.pi * audio_fx.note(m) * 1.003 * t) for m in ms)
    swell = 0.75 + 0.25 * np.sin(2 * np.pi * t / 7)
    out = (drone((45, 52, 57)) * (1 - after) + drone((45, 53, 60, 64)) * after) * 0.10 * swell   # A minor to F over A
    beat, step = 60 / 96, 0
    while step * beat / 2 < seconds:
        at = step * beat / 2
        k = int(0.22 * SR)
        x = np.arange(k) / SR
        f = audio_fx.note((57, 64, 60, 64)[step % 4] + (12 if at > reveal_at else 0))
        audio_fx._add(out, np.sin(2 * np.pi * f * x) * np.exp(-x * 18) * np.minimum(1, x / 0.004) * 0.22, int(at * SR))
        if step % 4 == 0:
            audio_fx._add(out, audio_fx.kick() * 0.35, int(at * SR))
        step += 1
    gap = np.clip((np.abs(t - (reveal_at - 0.3)) - 0.25) / 0.1, 0.05, 1)   # near-silence before the reveal
    out *= gap
    f = int(0.4 * SR)
    out[:f] *= np.linspace(0.3, 1, f)
    out[-f:] *= np.linspace(1, 0.3, f)
    return out / (np.abs(out).max() + 1e-9)


def mix(voice: np.ndarray, total: float, reveal_at: float, punches: list[float], music_db: float, workdir: Path) -> Path:
    n = int(total * SR)
    v = np.zeros(n)
    v[: min(n, len(voice))] = voice[:n]
    raw, clear, out = workdir / "v.wav", workdir / "v_clear.wav", workdir / "mix.wav"
    sf.write(str(raw), v, SR)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), "-af",
                    "highpass=f=90,equalizer=f=250:t=q:w=1:g=-2,equalizer=f=3200:t=q:w=1.2:g=3,"
                    "acompressor=threshold=-20dB:ratio=3:attack=5:release=80:makeup=2", str(clear)], check=True)
    v, _ = sf.read(str(clear))
    v = v[:n] / (np.abs(v).max() + 1e-9)
    fx = np.zeros(n)
    audio_fx._add(fx, audio_fx.impact(), 0)
    audio_fx._add(fx, audio_fx.whoosh(0.7), max(0, int((reveal_at - 0.75) * SR)))
    audio_fx._add(fx, audio_fx.impact(), int(reveal_at * SR))
    for p in punches:
        audio_fx._add(fx, audio_fx.pop() * 0.8, int(p * SR))
    y = v + score(total, reveal_at) * 10 ** ((music_db + 4) / 20) + fx / (np.abs(fx).max() + 1e-9) * 10 ** (-13 / 20)
    sf.write(str(raw), (y / (np.abs(y).max() + 1e-9) * 0.95).astype(np.float32), SR)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
                    "-ar", str(SR), str(out)], check=True)
    return out


# ---------- picture ----------
def _text_layer(lines: list[list[tuple[str, tuple]]], font, y: int, stroke: int) -> tuple[Image.Image, int]:
    """Centred lines of coloured words with a soft shadow. Returns the layer and its top."""
    lh = int(font.size * 1.14)
    im = Image.new("RGBA", (W, lh * len(lines) + 80), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    space = d.textlength(" ", font=font)
    for k, words in enumerate(lines):
        total = sum(d.textlength(w, font=font) for w, _ in words) + space * (len(words) - 1)
        x = (W - total) / 2
        for w, col in words:
            d.text((x, 30 + k * lh), w, font=font, fill=col, stroke_width=stroke, stroke_fill=(0, 0, 0))
            x += d.textlength(w, font=font) + space
    small = im.getchannel("A").resize((W // 4, im.height // 4)).filter(ImageFilter.GaussianBlur(4)).resize(im.size)
    shadow = Image.new("RGBA", im.size, (0, 0, 0, 0))
    shadow.putalpha(small.point(lambda a: int(a * 0.7)))
    shadow.alpha_composite(im)
    return shadow, y


def _wrap(words: list[str], font, max_w: int) -> list[list[str]]:
    d = ImageDraw.Draw(Image.new("L", (1, 1)))
    rows, cur = [], []
    for w in words:
        if cur and d.textlength(" ".join(cur + [w]), font=font) > max_w:
            rows.append(cur)
            cur = []
        cur.append(w)
    return rows + [cur]


def caption_chunks(words: list) -> list[list]:
    """Groups of up to 3 words that never run past punctuation."""
    out, cur = [], []
    for w in words:
        cur.append(w)
        if len(cur) == 3 or re.search(r"[.,?!;:]$", w.text):
            out.append(cur)
            cur = []
    return out + ([cur] if cur else [])


class Overlay:
    def __init__(self, script: StoryScript, timings: list[LineTiming], category: str, brand: str):
        self.accent = THEMES.get(category, THEMES["world"])[2]
        self.cap = _font("black", 92)
        self.items = []   # (start, end, layer, top, kind)
        # Opening hook
        size = 168
        words = script.hook_text.upper().split()
        while size > 90:
            f = _font("black", size)
            rows = _wrap(words, f, W - 120)
            d = ImageDraw.Draw(Image.new("L", (1, 1)))
            if len(rows) <= 4 and all(d.textlength(" ".join(r), font=f) <= W - 120 for r in rows):
                break
            size -= 8
        rows_c = [[(w, self.accent if i == len(rows) - 1 else (255, 255, 255)) for w in r] for i, r in enumerate(rows)]
        self.hook, self.hook_top = _text_layer(rows_c, f, 420, 12)
        # Big numbers
        for i, (line, tm) in enumerate(zip(script.lines, timings)):
            p = line.punch.strip().upper()
            if not p or tm.start < HOOK_SECONDS:
                continue
            key = re.sub(r"\W", "", p.split()[0]).lower()
            at = next((w.start for w in tm.words if key and key in re.sub(r"\W", "", w.text).lower()), tm.start)
            size = 300
            while size > 110 and ImageDraw.Draw(Image.new("L", (1, 1))).textlength(p, font=_font("black", size)) > W - 140:
                size -= 10
            layer, top = _text_layer([[(p, self.accent)]], _font("black", size), 560, 14)
            # Leaves with its own sentence; a number said last arrives a little early so it can be read
            end = timings[i + 1].start if i + 1 < len(timings) else tm.end
            at = max(tm.start, min(at, end - 1.2))
            self.items.append((at, min(end, at + PUNCH_SECONDS), layer, top))
        # Captions, one layer per spoken word
        self.caps = []
        for tm in timings:
            chunks = caption_chunks(tm.words)
            for ci, ch in enumerate(chunks):
                for k, w in enumerate(ch):
                    rows = _wrap([x.text.upper() for x in ch], self.cap, W - 200)
                    n, out = 0, []
                    for r in rows:
                        out.append([(x, CAPTION_YELLOW if n + j == k else (255, 255, 255)) for j, x in enumerate(r)])
                        n += len(r)
                    layer, top = _text_layer(out, self.cap, CAPTION_Y, 10)
                    self.caps.append((w.start, w.end, layer, top))
        self.brand = Image.new("RGBA", (W, 60), (0, 0, 0, 0))
        ImageDraw.Draw(self.brand).text((W / 2, 30), brand.upper(), font=_font("bold", 32), fill=(255, 255, 255, 170),
                                        stroke_width=2, stroke_fill=(0, 0, 0, 120), anchor="mm")
        shade = Image.linear_gradient("L").resize((W, 760)).point(lambda a: int(a * 0.5))
        self.shade = Image.new("RGBA", (W, 760), (0, 0, 0, 0))
        self.shade.putalpha(shade)

    @staticmethod
    def _pop(frame, layer, top, age):
        s = 1 + 0.35 * max(0.0, 1 - age / 0.12) ** 2   # lands from slightly larger
        if s > 1.01:
            big = layer.resize((int(layer.width * s), int(layer.height * s)), Image.BILINEAR)
            dx, dy = (big.width - W) // 2, (big.height - layer.height) // 2
            layer, top = big.crop((dx, 0, dx + W, big.height)), top - dy
        frame.paste(layer, (0, top), layer)

    def draw(self, frame: Image.Image, t: float, credit: Image.Image | None) -> None:
        frame.paste(self.shade, (0, H - 760), self.shade)
        frame.paste(self.brand, (0, 150), self.brand)
        if credit is not None:
            frame.paste(credit, (0, 205), credit)
        if t < HOOK_SECONDS:
            frame.paste(self.hook, (0, self.hook_top), self.hook)   # there from frame one: it is also the cover
        for a, b, layer, top in self.items:
            if a <= t < b:
                self._pop(frame, layer, top, t - a)
        cap = next((c for c in self.caps if c[0] <= t < c[1]), None)
        if cap:
            frame.paste(cap[2], (0, cap[3]), cap[2])


def _credit_layer(text: str) -> Image.Image:
    im = Image.new("RGBA", (W, 40), (0, 0, 0, 0))
    ImageDraw.Draw(im).text((W / 2, 20), text[:80], font=_font("medium", 22), fill=(255, 255, 255, 140), anchor="mm")
    return im


def render(script: StoryScript, timings: list[LineTiming], shots: list[list], audio: Path, total: float,
           category: str, brand: str, outdir: Path) -> Path:
    """Cut each shot to length, then draw text on top and encode once."""
    # Shot boundaries: a line's shots share its time; a shot with no picture extends its neighbour
    plan = []
    for i, tm in enumerate(timings):
        end = timings[i + 1].start if i + 1 < len(timings) else total
        have = [s for s in shots[i] if s is not None]
        for k, s in enumerate(have):
            plan.append([tm.start + (end - tm.start) * k / len(have), tm.start + (end - tm.start) * (k + 1) / len(have), s])
        if not have:
            if plan:
                plan[-1][1] = end
            else:
                plan.append([tm.start, end, None])
    plan[0][0] = 0.0
    if plan[0][2] is None:
        raise RuntimeError("no picture for the opening shot")
    cuts = [round(p[0] * FPS) for p in plan] + [round(total * FPS)]

    def cut(j):
        return footage.make_clip(plan[j][2], cuts[j + 1] - cuts[j], outdir / "shots" / f"{j:02d}.mp4", W, H, FPS, j)

    (outdir / "shots").mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(3) as pool:
        clips = list(pool.map(cut, range(len(plan))))
    (outdir / "shots" / "list.txt").write_text("".join(f"file '{c.resolve()}'\n" for c in clips))

    overlay = Overlay(script, timings, category, brand)
    credits = [_credit_layer(p[2].credit) for p in plan]
    out = outdir / "short.mp4"
    src = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i",
                            str(outdir / "shots" / "list.txt"), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                           stdout=subprocess.PIPE)
    enc = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                            "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-i", str(audio), "-c:v", "libx264",
                            "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
                            "-shortest", "-movflags", "+faststart", str(out)], stdin=subprocess.PIPE)
    j = n = 0
    while True:
        buf = src.stdout.read(W * H * 3)
        if len(buf) < W * H * 3:
            break
        while j + 1 < len(plan) and n >= cuts[j + 1]:
            j += 1
        frame = Image.frombytes("RGB", (W, H), buf)
        overlay.draw(frame, n / FPS, credits[j])
        enc.stdin.write(frame.tobytes())
        n += 1
    enc.stdin.close()
    if src.wait() or enc.wait():
        raise RuntimeError("ffmpeg failed")
    print(f"[story] {len(plan)} shots, {sum(p[2].is_video for p in plan)} moving, average {total / len(plan):.1f}s each; {n} frames")
    return out


# ---------- all together ----------
def make(source: str, category: str, cfg: dict, outdir: Path, script: StoryScript | None = None,
         shots: list[list] | None = None) -> Path:
    outdir.mkdir(parents=True, exist_ok=True)
    sc = cfg["script"]
    script = script or write_story(source, sc["model"], sc["effort"])
    print("[story] final: " + " / ".join(l.say for l in script.lines))
    (outdir / "script.json").write_text(script.model_dump_json(indent=2))
    shots = shots or find_shots(script, category, sc.get("picker_model", "claude-haiku-5-5"))
    v = cfg["voice"]
    voice, timings = speak(script.lines, outdir / "audio", v.get("kokoro_voice", "af_heart"), v.get("kokoro_speed", 1.12))
    total = timings[-1].end + 0.35
    reveal = next((t.start for l, t in zip(script.lines, timings) if l.reveal), total * 0.75)
    punches = [t.start for l, t in zip(script.lines, timings) if l.punch.strip()]
    audio = mix(voice, total, reveal, punches, cfg.get("audio", {}).get("music_db", -24), outdir / "audio")
    video = render(script, timings, shots, audio, total, category, cfg["channel"]["name"], outdir)
    credits = sorted({f"- {s.credit} ({s.page})" for row in shots for s in row if s})
    script.description += "\n\nFootage credits:\n" + "\n".join(credits)
    (outdir / "script.json").write_text(script.model_dump_json(indent=2))
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "0.5", "-i", str(video), "-frames:v", "1",
                    "-q:v", "3", str(outdir / "thumbnail.jpg")], check=True)
    print(f"[story] {video} ({total:.1f}s)")
    return video
