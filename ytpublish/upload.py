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


def _status(yt, video_id: str) -> dict | None:
    items = yt.videos().list(part="status", id=video_id).execute().get("items", [])
    return items[0]["status"] if items else None


def _locked(status: dict | None) -> bool:
    """True if YouTube kept a video we asked to be public from being public."""
    if not status:
        return False  # deleted, or not visible yet: no evidence either way
    return status.get("privacyStatus") != "public" or status.get("uploadStatus") in ("rejected", "failed")


def choose_privacy(wanted: str, state: dict) -> str:
    """Privacy to use for the next upload.

    YouTube API projects that haven't passed Google's API audit have their
    uploads locked to private, whatever we ask for. So when the config says
    "public", check the last public upload first: if YouTube locked it, switch
    to private (which can still be made public by hand in YouTube Studio) and
    remember that in the state file. Delete "public_locked" from the state file
    once the audit is approved to try public again.
    """
    if wanted != "public":
        return wanted
    if state.get("public_locked"):
        print(f"[upload] public uploads were locked by YouTube ({state['public_locked']}); uploading as private")
        return "private"
    last = next((p for p in reversed(state.get("published", []))
                 if p.get("privacy") == "public" and p.get("video_id")), None)
    if last:
        try:
            status = _status(_client(), last["video_id"])
        except Exception as exc:  # don't block the upload on a status check
            print(f"[upload] could not check {last['video_id']}: {exc}")
            return "public"
        if _locked(status):
            state["public_locked"] = f"video {last['video_id']} became {status}"
            print(f"[upload] YouTube locked public upload {last['video_id']} ({status}); "
                  "uploading as private until the API audit is approved")
            return "private"
    return "public"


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
    if privacy == "public":
        try:
            print(f"[upload] status now: {_status(yt, video_id)}")
        except Exception as exc:
            print(f"[upload] could not read status: {exc}")

    if thumbnail and thumbnail.exists():
        # Custom thumbnails need a phone-verified channel, and YouTube may ignore
        # them for Shorts. Failure here is not fatal.
        try:
            yt.thumbnails().set(videoId=video_id, media_body=MediaFileUpload(str(thumbnail))).execute()
        except Exception as exc:
            print(f"[upload] thumbnail not set: {exc}")
    return video_id
