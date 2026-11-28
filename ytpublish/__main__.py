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
import time
from pathlib import Path

import yaml

from . import news
from .render import Renderer
from .script import load_script, write_script
from .voice import synthesize

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state" / "published.json"


def load_state() -> dict:
    return json.loads(STATE.read_text()) if STATE.exists() else {"published": []}


def save_state(state: dict) -> None:
    STATE.parent.mkdir(exist_ok=True)
    state["published"] = state["published"][-300:]
    STATE.write_text(json.dumps(state, indent=2) + "\n")


def build(script, cfg, outdir: Path) -> tuple[Path, Path]:
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "script.json").write_text(script.model_dump_json(indent=2))
    v = cfg["voice"]
    audio, timings = synthesize(
        [s.narration for s in script.slides], outdir / "audio", v["engine"], v["edge_voice"], v["rate"]
    )
    vid = cfg["video"]
    r = Renderer(script, timings, cfg["channel"]["name"], vid["width"], vid["height"], vid["fps"])
    t0 = time.time()
    video = r.render(audio, outdir / "short.mp4")
    thumb = r.thumbnail(outdir / "thumbnail.jpg")
    print(f"[render] {video} ({r.duration:.1f}s video, rendered in {time.time() - t0:.0f}s)")
    return video, thumb


def main() -> None:
    ap = argparse.ArgumentParser(prog="ytpublish")
    ap.add_argument("--config", default=str(ROOT / "config.yaml"))
    ap.add_argument("--sample", action="store_true", help="render samples/sample_script.json offline")
    ap.add_argument("--dry-run", action="store_true", help="don't upload")
    ap.add_argument("--list", action="store_true", help="print trending ranking and exit")
    ap.add_argument("--voice", choices=["edge", "espeak"], help="override voice engine")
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

    sc = cfg["script"]
    made = 0
    for story in ranked[:5]:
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
            from .upload import upload

            y = cfg["youtube"]
            entry["video_id"] = upload(
                video, thumb, script.title, script.description, script.tags,
                y["privacy"], y["category_id"], y["default_language"], y["contains_synthetic_media"],
            )
            state["published"].append(entry)
            save_state(state)
        made += 1


if __name__ == "__main__":
    main()
