"""Print public view, like and comment counts for the Shorts in the state file."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ytpublish.upload import _client  # noqa: E402

rows = [p for p in json.loads((ROOT / "state" / "published.json").read_text())["published"] if p.get("video_id")]
yt, stats = _client(), {}
for i in range(0, len(rows), 50):
    ids = ",".join(p["video_id"] for p in rows[i:i + 50])
    for it in yt.videos().list(part="statistics,status,contentDetails", id=ids).execute().get("items", []):
        stats[it["id"]] = it
for p in rows:
    it = stats.get(p["video_id"])
    if not it:
        print(f"[stats] {p['at']} | missing | {p['title']}")
        continue
    s = it["statistics"]
    print(f"[stats] {p['at']} | {it['status']['privacyStatus']} | {s.get('viewCount', 0)} views | {s.get('likeCount', 0)} likes | "
          f"{s.get('commentCount', 0)} comments | {it['contentDetails']['duration']} | {p['title']}")
