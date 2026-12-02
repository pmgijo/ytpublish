"""ytpublish: latest news -> scripted, voiced, rendered YouTube Short -> upload.

Usage:
  python -m ytpublish --sample            # render the bundled sample, no keys needed
  python -m ytpublish --dry-run           # pick a real story, write + render, don't upload
  python -m ytpublish                     # full run: pick, write, render, upload
  python -m ytpublish --list              # show the current trending ranking
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import time
from pathlib import Path

import yaml

from . import news
from .render import Renderer
from .script import choose_stories, load_script, write_script
from .voice import synthesize

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state" / "published.json"


def load_state() -> dict:
    return json.loads(STATE.read_text()) if STATE.exists() else {"published": []}


def save_state(state: dict) -> None:
    STATE.parent.mkdir(exist_ok=True)
    state["published"] = state["published"][-300:]
    STATE.write_text(json.dumps(state, indent=2) + "\n")


def build(script, cfg, outdir: Path, photos=None) -> tuple[Path, Path]:
    outdir.mkdir(parents=True, exist_ok=True)
    if photos is None:
        from .media import photos_for

        photos = photos_for([s.image_query for s in script.slides],
                            [getattr(s, "broll_query", "") for s in script.slides], script.category)
    credits = sorted({p.credit for p in photos if p})
    if credits and "Photo credits" not in script.description:
        script.description += "\n\nPhoto credits:\n" + "\n".join(
            f"- {c}" + (f" ({p.source_url})" if p.source_url else "")
            for c in credits for p in [next(x for x in photos if x and x.credit == c)])
    (outdir / "script.json").write_text(script.model_dump_json(indent=2))
    v = cfg["voice"]
    voice, timings = synthesize(
        [s.narration for s in script.slides], outdir / "audio", v["engine"], v.get("edge_voice", ""),
        v.get("rate", "+0%"), v.get("kokoro_voice", "af_heart"), v.get("kokoro_speed", 1.1),
    )
    vid = cfg["video"]
    r = Renderer(script, timings, cfg["channel"]["name"], vid["width"], vid["height"], vid["fps"],
                 photos=photos)
    audio = mix_audio(voice, timings, r.duration, cfg.get("audio", {}), outdir / "audio")
    t0 = time.time()
    video = r.render(audio, outdir / "short.mp4")
    thumb = r.thumbnail(outdir / "thumbnail.jpg")
    print(f"[render] {video} ({r.duration:.1f}s video, rendered in {time.time() - t0:.0f}s)")
    return video, thumb


def mix_audio(voice_wav: Path, timings, duration: float, acfg: dict, workdir: Path) -> Path:
    """Add background music, swooshes and the hook impact; normalise loudness for Shorts."""
    import numpy as np
    import soundfile as sf

    from . import audio_fx

    # Clearer voice: cut rumble, lift presence, even out the level
    clear = workdir / "voice_clear.wav"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(voice_wav), "-af",
                    "highpass=f=90,equalizer=f=250:t=q:w=1:g=-2,equalizer=f=3200:t=q:w=1.2:g=3,"
                    "acompressor=threshold=-20dB:ratio=3:attack=5:release=80:makeup=2",
                    str(clear)], check=True)
    voice, sr = sf.read(str(clear), always_2d=False)
    if voice.ndim > 1:
        voice = voice.mean(axis=1)
    assert sr == audio_fx.SR
    track = None
    tracks = sorted((ROOT / acfg.get("music_dir", "music")).glob("*.mp3"))
    if acfg.get("music", True) and tracks:
        pick = tracks[int(time.time() // 60) % len(tracks)]
        track = audio_fx.load_track(pick, duration, seed=int(time.time()))
        print(f"[music] {pick.name}" if track is not None else "[music] using generated music")
    if track is None and acfg.get("generated") == "pad":
        track = audio_fx.pad(duration, seed=int(time.time()))
    if acfg.get("music", True) or acfg.get("sfx", True):
        mixed = audio_fx.mix(voice, [t.start for t in timings], duration,
                             music_db=acfg.get("music_db", -19) if acfg.get("music", True) else -120,
                             sfx_db=acfg.get("sfx_db", -9) if acfg.get("sfx", True) else -120,
                             track=track, duck_depth=acfg.get("duck_depth", 0.6))
    else:
        mixed = voice
    raw = workdir / "mix_raw.wav"
    sf.write(str(raw), np.asarray(mixed, dtype=np.float32), sr)
    out = workdir / "mix.wav"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), "-af",
                    "loudnorm=I=-14:TP=-1.5:LRA=11", "-ar", "44100", str(out)], check=True)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(prog="ytpublish")
    ap.add_argument("--config", default=str(ROOT / "config.yaml"))
    ap.add_argument("--sample", action="store_true", help="render samples/sample_script.json offline")
    ap.add_argument("--dry-run", action="store_true", help="don't upload")
    ap.add_argument("--list", action="store_true", help="print trending ranking and exit")
    ap.add_argument("--voice", choices=["kokoro", "edge", "espeak"], help="override voice engine")
    ap.add_argument("--out", default=str(ROOT / "out"))
    args = ap.parse_args()

    cfg = yaml.safe_load(Path(args.config).read_text())
    if args.voice:
        cfg["voice"]["engine"] = args.voice
    stamp = time.strftime("%Y%m%d-%H%M%S")

    if args.sample:
        script = load_script(ROOT / "samples" / "sample_script.json")
        build(script, cfg, Path(args.out) / f"sample-{stamp}")
        return

    state = load_state()
    done = {p["key"] for p in state["published"]}
    stories = news.fetch_stories(cfg["news"]["feeds"], cfg["news"]["max_age_hours"])
    ranked = news.rank(stories, cfg["news"].get("skip_keywords", []), done)
    if args.list:
        for s in ranked[:15]:
            print(f"{s.score:6.1f}  [{s.category}] {s.title}  ({1 + len(s.related)} reports)")
        return
    if not ranked:
        print("[run] nothing new to publish")
        return

    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise SystemExit("ANTHROPIC_API_KEY is not set: add it under GitHub > Settings > Secrets and variables > Actions")
    if not args.dry_run:
        missing = [k for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN") if not os.environ.get(k)]
        if missing:
            raise SystemExit(f"Missing YouTube secrets: {', '.join(missing)}")

    sc = cfg["script"]
    candidates = ranked[:30]
    try:
        order = choose_stories([f"[{s.category}] {s.title}" for s in candidates], sc.get("picker_model", "claude-haiku-5-5"))
        print(f"[run] picker kept {len(order)} of {len(candidates)} stories")
        candidates = [candidates[i] for i in order]
    except Exception as exc:
        print(f"[run] story picker failed, using raw ranking: {exc}")
    made = 0
    for story in candidates[:5]:
        if made >= cfg["youtube"]["max_uploads_per_run"]:
            break
        print(f"[run] story: {story.title} ({1 + len(story.related)} reports)")
        brief = news.story_brief(story)
        try:
            script = write_script(brief, sc["model"], sc["effort"], sc["target_seconds"])
        except Exception as exc:
            print(f"[run] script failed, trying next story: {exc}")
            continue
        script.category = story.category
        outdir = Path(args.out) / f"{stamp}-{story.key()[:40]}"
        (outdir).mkdir(parents=True, exist_ok=True)
        (outdir / "brief.txt").write_text(brief)
        video, thumb = build(script, cfg, outdir)
        entry = {"key": story.key(), "title": script.title, "at": stamp}
        if not args.dry_run:
            from .upload import choose_privacy, upload

            y = cfg["youtube"]
            entry["privacy"] = choose_privacy(y["privacy"], state)
            entry["video_id"] = upload(
                video, thumb, script.title, script.description, script.tags,
                entry["privacy"], y["category_id"], y["default_language"], y["contains_synthetic_media"],
            )
            state["published"].append(entry)
            save_state(state)
        made += 1
    if made == 0:
        raise SystemExit("No Short was made this run (see errors above)")


if __name__ == "__main__":
    main()
