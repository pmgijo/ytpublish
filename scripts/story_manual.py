"""Story-mode Short from a hand-written script, without calling Claude.

First run (no "picks" in the JSON): saves contact sheets of the footage found
for each shot to out/sheets/. Second run: renders with the chosen footage.

"picks" is a list, one entry per shot in order: {"url", "page", "title", "credit", "at", "focus"}.
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

from ytpublish import footage, story  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("script")
ap.add_argument("--category", default="science")
a = ap.parse_args()
data = json.loads((ROOT / a.script).read_text())
picks = data.pop("picks", None)
script = story.StoryScript.model_validate(data)

if picks is None:
    out = ROOT / "out" / "sheets"
    out.mkdir(parents=True, exist_ok=True)
    jobs, found = story.gather_all(script, a.category)
    index = []
    for n, ((li, si, sh), cands) in enumerate(zip(jobs, found)):
        sheet = Image.new("RGB", (6 * 330, 3 * 210), "black")
        d = ImageDraw.Draw(sheet)
        for k, c in enumerate(cands[:18]):
            im = c.frame.copy()
            im.thumbnail((326, 186))
            x, y = (k % 6) * 330, (k // 6) * 210
            sheet.paste(im, (x, y + 20))
            d.text((x + 4, y + 4), f"{n}.{k} {'V' if c.is_video else 'P'} {c.title[:44]}", fill="yellow")
        sheet.save(out / f"shot{n:02d}.jpg", quality=80)
        index.append({"shot": sh.show, "cands": [
            {"url": c.url, "page": c.page, "title": c.title, "credit": c.credit, "at": c.at, "video": c.is_video, "still": c.still} for c in cands]})
    (out / "candidates.json").write_text(json.dumps(index, indent=1))
    print("[story] sheets saved")
else:
    import io
    it, shots = iter(picks), []
    for l in script.lines:
        row = []
        for _ in l.shots:
            p = next(it)
            still = None
            if not p["url"] or p.get("still"):
                still = Image.open(io.BytesIO(footage._polite_get(p["still"]))).convert("RGB")
            row.append(footage.Clip(p["url"], p["page"], p["title"], p["credit"], still, still is None, p["at"],
                                     focus=p.get("focus", 0.5)))
        shots.append(row)
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
    story.make("", a.category, cfg, ROOT / "out" / time.strftime("story-%Y%m%d-%H%M%S"), script, shots)
