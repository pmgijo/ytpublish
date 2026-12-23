"""Make one story-mode Short from article links, without uploading it.

  python scripts/story_sample.py --category space URL [URL ...]
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import trafilatura  # noqa: E402
import yaml  # noqa: E402

from ytpublish import story  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("urls", nargs="+")
    ap.add_argument("--category", default="science")
    ap.add_argument("--script", help="reuse a script.json instead of writing a new one")
    a = ap.parse_args()
    parts = []
    for u in a.urls:
        text = trafilatura.extract(trafilatura.fetch_url(u) or "") or ""
        print(f"[story] {u}: {len(text)} characters")
        if len(text) > 500:
            parts.append(f"{u}\n{text[:9000]}")
    if not parts:
        raise SystemExit("could not read any of the articles")
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
    script = story.StoryScript.model_validate(json.loads(Path(a.script).read_text())) if a.script else None
    story.make("\n\n---\n\n".join(parts), a.category, cfg, ROOT / "out" / time.strftime("story-%Y%m%d-%H%M%S"), script)


if __name__ == "__main__":
    main()
