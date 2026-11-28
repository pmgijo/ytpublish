"""One-time sign-in to get a YouTube refresh token.

1. In Google Cloud Console create an OAuth client of type "Desktop app" and
   download its JSON as client_secret.json next to this script's folder.
2. Run:  python scripts/youtube_auth.py client_secret.json
3. A browser opens; sign in with the Google account that owns the channel.
4. Copy the three printed values into GitHub > Settings > Secrets > Actions.
"""
import json
import sys

from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube"]


def main(path: str) -> None:
    flow = InstalledAppFlow.from_client_secrets_file(path, SCOPES)
    creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")
    info = json.load(open(path))
    client = info.get("installed") or info.get("web")
    print("\nAdd these as GitHub Actions secrets:\n")
    print(f"YT_CLIENT_ID={client['client_id']}")
    print(f"YT_CLIENT_SECRET={client['client_secret']}")
    print(f"YT_REFRESH_TOKEN={creds.refresh_token}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "client_secret.json")
