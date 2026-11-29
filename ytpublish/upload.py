"""Upload a rendered Short with the YouTube Data API v3.

Credentials come from environment variables so they can live in GitHub
Actions secrets:
  YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN
Run `python scripts/youtube_auth.py` once on your own computer to get them.
"""
from __future__ import annotations

import os
from pathlib import Path

SCOPES = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube"]


def _client():
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    missing = [k for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN") if not os.environ.get(k)]
    if missing:
        raise RuntimeError(f"Missing YouTube credentials: {', '.join(missing)}")
    creds = Credentials(
        token=None,
        refresh_token=os.environ["YT_REFRESH_TOKEN"],
        client_id=os.environ["YT_CLIENT_ID"],
        client_secret=os.environ["YT_CLIENT_SECRET"],
        token_uri="https://oauth2.googleapis.com/token",
        # No scopes here: on refresh, Google then returns whatever scopes the token was
        # granted. Asking for scopes it wasn't granted fails with "invalid_scope".
    )
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def upload(video: Path, thumbnail: Path | None, title: str, description: str, tags: list[str],
           privacy: str, category_id: str, language: str, synthetic: bool) -> str:
    from googleapiclient.http import MediaFileUpload

    yt = _client()
    body = {
        "snippet": {
            "title": title[:100],
            "description": description[:4900],
            "tags": tags[:30],
            "categoryId": category_id,
            "defaultLanguage": language,
            "defaultAudioLanguage": language,
        },
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": False,
            # YouTube's altered/synthetic content disclosure.
            "containsSyntheticMedia": synthetic,
        },
    }
    req = yt.videos().insert(
        part="snippet,status",
        body=body,
        media_body=MediaFileUpload(str(video), mimetype="video/mp4", chunksize=-1, resumable=True),
    )
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    video_id = resp["id"]
    print(f"[upload] https://youtube.com/shorts/{video_id} ({privacy})")

    if thumbnail and thumbnail.exists():
        # Custom thumbnails need a phone-verified channel, and YouTube may ignore
        # them for Shorts. Failure here is not fatal.
        try:
            yt.thumbnails().set(videoId=video_id, media_body=MediaFileUpload(str(thumbnail))).execute()
        except Exception as exc:
            print(f"[upload] thumbnail not set: {exc}")
    return video_id
