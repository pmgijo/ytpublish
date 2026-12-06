"""Daily Grace: a Bible story retold as a short moral story, with painted scenes.

Usage:
  python -m ytpublish.grace --sample      # render samples/grace_sample.json (no keys needed)
  python -m ytpublish.grace --dry-run     # Claude picks + writes a story, paint, render; no upload
  python -m ytpublish.grace               # full run, including upload

Runs separately from the NewsDrop channel: own config (config-grace.yaml), own
state (state/grace_published.json), own workflow (.github/workflows/grace.yml).
"""
from __future__ import annotations

import argparse
import io
import json
import os
import random
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from .__main__ import mix_audio
from .grace_render import GraceRenderer
from .voice import synthesize

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state" / "grace_published.json"
UA = "ytpublish/0.5 (Daily Grace story shorts; see GitHub repo)"


# ---------------- script ----------------
class Scene(BaseModel):
    narration: str = Field(description="What the narrator says over this picture: 1-2 short spoken sentences")
    image_prompt: str = Field(description="What the painting shows, 15-35 words: who is in it (using the same look as `characters`), what they are doing, setting, mood, camera angle. No text in the image.")
    painting_query: str = Field(description="2-5 word Wikimedia Commons search for a classical public-domain painting of this moment, e.g. 'Rembrandt prodigal son', 'Gustave Dore Daniel lions'")


class GraceScript(BaseModel):
    story_key: str = Field(description="Short unique id for the story, e.g. 'prodigal-son', 'david-goliath'")
    story_title: str = Field(description="On-screen story title, 2-6 words, e.g. 'The Lost Son Comes Home'")
    bible_reference: str = Field(description="Where the story is, e.g. 'Luke 15:11-32'")
    characters: str = Field(description="Fixed visual description of the main characters so every painting matches, e.g. 'a young man with short dark curly hair and a short beard in a torn brown tunic; his old father with a long white beard in a blue robe'")
    hook_line: str = Field(description="The first spoken sentence: dramatic, curiosity-driven, true to the story")
    scenes: list[Scene] = Field(description="6-8 scenes in story order. Scene 1 opens with the hook; the second-to-last turns the story into a moral for today; the last gives the verse and invites viewers to follow.")
    moral: str = Field(description="The lesson in at most 9 words, shown on screen, e.g. 'No one is too far for grace.'")
    verse_text: str = Field(description="One key verse quoted word for word from the World English Bible (public domain), at most 30 words")
    verse_reference: str = Field(description="Reference of verse_text, e.g. 'Genesis 50:20'")
    title: str = Field(description="YouTube title, max 70 chars, curiosity-driven, ends with #Shorts")
    description: str = Field(description="2-3 warm sentences about the story and its lesson, then the Bible reference")
    tags: list[str] = Field(description="10-15 search tags")
    thumbnail_text: str = Field(description="2-5 dramatic words for the cover frame")


SYSTEM_PROMPT = """You write scripts for "Daily Grace", a YouTube Shorts channel that retells Bible stories
as short, moving moral stories over painted scenes.

Each Short is about {seconds} seconds read aloud at a calm storytelling pace (about {words} words of
narration in total), in 6-8 scenes.

How a Daily Grace story works:
- Hook first. The first line drops the viewer into the most dramatic moment or a question, e.g.
  "His own brothers sold him as a slave. Twenty years later, they bowed before him."
- Tell the story vividly and simply, like a storyteller, in short spoken sentences. Present tense
  or simple past. Build to the turning point.
- Then turn it into a moral for the viewer's life today in one or two warm sentences
  ("Maybe you feel forgotten too...").
- The last scene says the verse and its reference, then a gentle invitation such as
  "Follow for a new Bible story every day."

Faithfulness rules, because the audience cares deeply about Scripture:
- Stay true to the Bible text. Do not add events, dialogue or outcomes that are not in it. Small
  scene-setting details (the wind, the dark night) are fine.
- Quote verses word for word from the World English Bible only. Give the right reference.
- Speak with reverence and warmth. Never preachy, sarcastic, scary or divisive. No denominational
  arguments, politics or current events.
- No "in today's video", no hashtags or emojis in narration.

Paintings: every scene gets an image_prompt describing one clear, beautiful moment. Reuse the exact
`characters` description so people look the same in every scene. Show God's presence as light,
clouds or rays, never as a human figure. Angels may appear as radiant figures with wings.
No gore: show danger through mood (shadows, storm) rather than injury.

Variety: choose a story that is NOT in the list of stories already told. Mix famous stories with
lesser-known gems. Today's theme suggestion: {theme}."""

THEMES = [
    "a parable Jesus told", "an Old Testament hero of faith", "a miracle of Jesus",
    "a woman of faith in the Bible", "a lesser-known Old Testament story", "a lesson from Proverbs or Ecclesiastes told through a Bible story",
    "a story about forgiveness", "a story about courage", "a story about patience and trust in God's timing",
    "a story about kindness to strangers", "a story from the early church in Acts", "a story about humility",
]


def write_script(cfg: dict, told: list[str], theme: str) -> GraceScript:
    import anthropic

    sc = cfg["script"]
    seconds = sc.get("target_seconds", 55)
    system = SYSTEM_PROMPT.format(seconds=seconds, words=int(seconds * 2.5), theme=theme)
    told_text = "\n".join(f"- {t}" for t in told[-200:]) or "(none yet)"
    response = anthropic.Anthropic().beta.messages.parse(
        model=sc["model"],
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": sc.get("effort", "medium")},
        system=system,
        messages=[{"role": "user", "content": f"Stories already told:\n{told_text}\n\nWrite today's story."}],
        output_format=GraceScript,
    )
    if response.stop_reason == "refusal" or response.parsed_output is None:
        raise RuntimeError(f"Script generation stopped: {response.stop_reason}")
    return response.parsed_output


# ---------------- paintings ----------------
def _get(url: str, timeout: int = 120, headers: dict | None = None) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def pollinations(prompt: str, seed: int, model: str = "flux"):
    from PIL import Image

    token = os.environ.get("POLLINATIONS_TOKEN", "")
    params = {"width": 864, "height": 1536, "seed": seed, "model": model, "nologo": "true", "private": "true"}
    q = urllib.parse.quote(prompt[:900])
    urls = [f"https://image.pollinations.ai/prompt/{q}?" + urllib.parse.urlencode(params)]
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
        urls.insert(0, f"https://gen.pollinations.ai/image/{q}?" + urllib.parse.urlencode(params))
    last = None
    for attempt in range(3):
        for url in urls:
            try:
                data = _get(url, timeout=150, headers=headers)
                img = Image.open(io.BytesIO(data)).convert("RGB")
                if img.width >= 500:
                    return img
            except Exception as exc:
                last = exc
        time.sleep(8 * (attempt + 1))
    raise RuntimeError(f"pollinations failed: {last}")


def paintings_for(script: GraceScript, cfg: dict, outdir: Path):
    """One picture per scene: generated painting, else a public-domain classical painting."""
    from .media import Photo, commons_search

    icfg = cfg.get("images", {})
    seed = random.Random(script.story_key).randint(1, 10**6)
    out = []
    for i, scene in enumerate(script.scenes):
        photo = None
        if icfg.get("provider", "pollinations") == "pollinations":
            prompt = f"{scene.image_prompt}. Characters: {script.characters}. Style: {icfg.get('style', '')}"
            try:
                img = pollinations(prompt, seed + i, icfg.get("model", "flux"))
                img.save(outdir / f"scene_{i}.jpg", quality=92)
                photo = Photo(img, "", "")
                print(f"[paint] scene {i + 1}: generated {img.size}")
            except Exception as exc:
                print(f"[paint] scene {i + 1}: {exc}")
        if photo is None and scene.painting_query:
            try:
                found = [p for p in commons_search(scene.painting_query) if p.source_url not in {x.source_url for x in out if x}]
                if found:
                    photo = found[0]
                    print(f"[paint] scene {i + 1}: classical painting {photo.source_url}")
            except Exception as exc:
                print(f"[paint] scene {i + 1}: commons failed: {exc}")
        out.append(photo)
        time.sleep(2)
    return out


# ---------------- build ----------------
def build(script: GraceScript, cfg: dict, outdir: Path, paintings=None):
    outdir.mkdir(parents=True, exist_ok=True)
    if paintings is None:
        paintings = paintings_for(script, cfg, outdir)
    credits = sorted({p.credit for p in paintings if p and p.credit})
    desc = script.description
    if credits:
        desc += "\n\nPainting credits:\n" + "\n".join(f"- {c}" for c in credits)
    if any(p and not p.credit for p in paintings):
        desc += "\n\nScenes are AI-generated illustrations. Narration is an AI voice."
    script.description = desc
    (outdir / "script.json").write_text(script.model_dump_json(indent=2))
    v = cfg["voice"]
    voice, timings = synthesize(
        [s.narration for s in script.scenes], outdir / "audio", v["engine"], v.get("edge_voice", ""),
        v.get("rate", "+0%"), v.get("kokoro_voice", "af_heart"), v.get("kokoro_speed", 1.0),
    )
    vid = cfg["video"]
    r = GraceRenderer(script, timings, cfg["channel"]["name"], vid["width"], vid["height"], vid["fps"], paintings)
    audio = mix_audio(voice, timings, r.duration, cfg.get("audio", {}), outdir / "audio")
    t0 = time.time()
    video = r.render(audio, outdir / "short.mp4")
    thumb = r.thumbnail(outdir / "thumbnail.jpg")
    print(f"[render] {video} ({r.duration:.1f}s video, rendered in {time.time() - t0:.0f}s)")
    return video, thumb


def build_parable(script, cfg: dict, outdir: Path):
    from .parable import ParableRenderer

    outdir.mkdir(parents=True, exist_ok=True)
    script.description += "\n\nAnimated parable. Narration is an AI voice."
    (outdir / "script.json").write_text(script.model_dump_json(indent=2))
    v = cfg["voice"]
    voice, timings = synthesize(
        [b.narration for b in script.beats], outdir / "audio", v["engine"], v.get("edge_voice", ""),
        v.get("rate", "+0%"), v.get("kokoro_voice", "af_heart"), v.get("kokoro_speed", 1.0),
    )
    r = ParableRenderer(script, timings, cfg["channel"]["name"], cfg["video"]["fps"])
    audio = mix_audio(voice, timings, r.duration, cfg.get("audio", {}), outdir / "audio")
    t0 = time.time()
    video = r.render(audio, outdir / "short.mp4")
    thumb = r.thumbnail(outdir / "thumbnail.jpg")
    print(f"[render] {video} ({r.duration:.1f}s video, rendered in {time.time() - t0:.0f}s)")
    return video, thumb


def build_stage(script, cfg: dict, outdir: Path, article: dict | None = None):
    from .stage import StageRenderer

    outdir.mkdir(parents=True, exist_ok=True)
    if article:
        script.description += f"\n\nInspired by \"{article['title']}\" by Zac Poonen: {article['url']}"
    script.description += "\n\nAnimated with stick figures. Narration is an AI voice."
    (outdir / "script.json").write_text(script.model_dump_json(indent=2))
    v = cfg["voice"]
    voice, timings = synthesize(
        [b.narration for b in script.beats], outdir / "audio", v["engine"], v.get("edge_voice", ""),
        v.get("rate", "+0%"), v.get("kokoro_voice", "af_heart"), v.get("kokoro_speed", 1.0),
    )
    r = StageRenderer(script, timings, cfg["channel"]["name"], cfg["video"]["fps"])
    audio = mix_audio(voice, timings, r.duration, cfg.get("audio", {}), outdir / "audio")
    t0 = time.time()
    video = r.render(audio, outdir / "short.mp4")
    thumb = r.thumbnail(outdir / "thumbnail.jpg")
    print(f"[render] {video} ({r.duration:.1f}s video, rendered in {time.time() - t0:.0f}s)")
    return video, thumb


def load_state() -> dict:
    return json.loads(STATE.read_text()) if STATE.exists() else {"published": []}


def main() -> None:
    ap = argparse.ArgumentParser(prog="ytpublish.grace")
    ap.add_argument("--config", default=str(ROOT / "config-grace.yaml"))
    ap.add_argument("--sample", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-paint", action="store_true", help="skip image generation (layout test)")
    ap.add_argument("--theme", default="", help="override today's theme")
    ap.add_argument("--out", default=str(ROOT / "out"))
    args = ap.parse_args()
    cfg = yaml.safe_load(Path(args.config).read_text())
    stamp = time.strftime("%Y%m%d-%H%M%S")

    style = cfg.get("style", "parable")
    if style == "stage":
        from . import stage as mod
        Script, build_fn, sample = mod.StageScript, build_stage, "stage_sample.json"
    elif style == "parable":
        from . import parable as mod
        Script, build_fn, sample = mod.ParableScript, build_parable, "parable_sample.json"
    else:
        mod = None
        Script, build_fn, sample = GraceScript, build, "grace_sample.json"

    if args.sample and style in ("parable", "stage"):
        script = Script.model_validate_json((ROOT / "samples" / sample).read_text())
        build_fn(script, cfg, Path(args.out) / f"grace-sample-{stamp}")
        return
    if args.sample:
        script = GraceScript.model_validate_json((ROOT / "samples" / "grace_sample.json").read_text())
        build(script, cfg, Path(args.out) / f"grace-sample-{stamp}",
              [None] * len(script.scenes) if args.no_paint else None)
        return

    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise SystemExit("ANTHROPIC_API_KEY is not set")
    if not args.dry_run:
        missing = [k for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN") if not os.environ.get(k)]
        if missing:
            raise SystemExit(f"Missing YouTube secrets for Daily Grace: {', '.join(missing)}")

    state = load_state()
    told = [f"{p['title']} ({p.get('reference', '')}) {p.get('pair', '')}".strip() for p in state["published"]]
    keys = {p["key"] for p in state["published"]}
    themes = mod.THEMES if mod else THEMES
    theme = args.theme or themes[len(state["published"]) % len(themes)]
    article = None
    if style == "stage":
        # Every other Short draws on a Zac Poonen article from cfcindia.com (Gijo, 2026-12-05);
        # the rest come straight from a Bible theme.
        every = int(cfg.get("cfcindia_every", 2) or 0)
        if not args.theme and every and len(state["published"]) % every == 0:
            used_urls = {p.get("source", "") for p in state["published"]}
            try:
                article = mod.cfc_article(used_urls, seed=len(state["published"]))
            except Exception as exc:
                print(f"[cfc] failed: {exc}")
    print(f"[grace] theme: {'cfcindia.com: ' + article['title'] if article else theme}")
    queued = sorted((ROOT / "queue" / "grace").glob("*.json"))
    for attempt in range(3):
        if queued:  # approved scripts waiting to be posted go first
            script = Script.model_validate_json(queued[0].read_text())
            print(f"[grace] posting queued script {queued[0].name}")
            article = None
            break
        if style == "stage":
            script = mod.write_script(cfg, told, theme, article)
        else:
            script = (mod.write_script if mod else write_script)(cfg, told, theme)
        if script.story_key not in keys:
            break
        told.append(f"{script.story_title} ({script.bible_reference})")
        print(f"[grace] {script.story_key} was already told, asking again")
    print(f"[grace] story: {script.story_title} ({script.bible_reference})")
    outdir = Path(args.out) / f"grace-{stamp}-{re.sub(r'[^a-z0-9-]', '', script.story_key.lower())[:40]}"
    if style == "stage":
        video, thumb = build_fn(script, cfg, outdir, article)
    else:
        video, thumb = build_fn(script, cfg, outdir)
    if args.dry_run:
        return
    from .upload import choose_privacy, upload

    y = cfg["youtube"]
    privacy = choose_privacy(y["privacy"], state)
    vid = upload(video, thumb, script.title, script.description, script.tags,
                 privacy, y["category_id"], y["default_language"], y["contains_synthetic_media"])
    state["published"].append({"key": script.story_key, "title": script.story_title,
                               "reference": script.bible_reference, "video_id": vid, "at": stamp,
                               "privacy": privacy, "style": style,
                               "source": article["url"] if article else "bible",
                               "pair": (f"{script.left_label} vs {script.right_label}, {script.object}"
                                        if hasattr(script, "left_label") else "")})
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(state, indent=2) + "\n")
    if queued and script.story_key == Script.model_validate_json(queued[0].read_text()).story_key:
        queued[0].unlink()


if __name__ == "__main__":
    main()
