"""Decide whether a scheduled run should publish now.

GitHub's cron is unreliable: it often runs late and sometimes skips a slot.
So the workflow wakes up often (every 20 minutes), and this script says
whether a Short is due, based on what was already published today:

  - only inside the posting hours (local time),
  - at most N uploads per local day (weekday / weekend limits),
  - at least --gap minutes since the last upload.

Writes `due=true|false` to $GITHUB_OUTPUT (and prints the reason).
Standard library only, so it runs before any dependencies are installed.
"""
from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", required=True)
    ap.add_argument("--tz", default="Australia/Sydney")
    ap.add_argument("--start", type=int, default=8, help="first posting hour (local)")
    ap.add_argument("--end", type=int, default=19, help="no new posts from this hour (local)")
    ap.add_argument("--weekday-max", type=int, default=6)
    ap.add_argument("--weekend-max", type=int, default=3)
    ap.add_argument("--gap", type=int, default=100, help="minutes between uploads")
    a = ap.parse_args()

    tz = ZoneInfo(a.tz)
    now = datetime.now(timezone.utc).astimezone(tz)
    path = Path(a.state)
    entries = json.loads(path.read_text()).get("published", []) if path.exists() else []
    times = []
    for e in entries:
        try:  # "at" is written in UTC as YYYYmmdd-HHMMSS by the runner
            times.append(datetime.strptime(e["at"], "%Y%m%d-%H%M%S").replace(tzinfo=timezone.utc).astimezone(tz))
        except (KeyError, ValueError):
            pass
    today = [t for t in times if t.date() == now.date()]
    limit = a.weekend_max if now.weekday() >= 5 else a.weekday_max
    last = max(times) if times else None
    since = (now - last).total_seconds() / 60 if last else 1e9
    # Spread the day's posts across the window: the gap shrinks if we're behind.
    window_left = max(0.0, (a.end - (now.hour + now.minute / 60)) * 60)
    posts_left = limit - len(today)

    if not (a.start <= now.hour < a.end):
        due, why = False, f"outside posting hours ({now:%H:%M} {a.tz})"
    elif posts_left <= 0:
        due, why = False, f"daily limit reached ({len(today)}/{limit})"
    elif since < 45:
        due, why = False, f"last upload only {since:.0f} min ago"
    elif since < a.gap and window_left / posts_left >= a.gap * 0.6:
        due, why = False, f"last upload {since:.0f} min ago (gap {a.gap})"
    else:
        due, why = True, f"{len(today)}/{limit} posted today, last {since:.0f} min ago"
    print(f"[due] {'YES' if due else 'no'}: {why}")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            f.write(f"due={'true' if due else 'false'}\n")


if __name__ == "__main__":
    main()
