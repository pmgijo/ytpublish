# ytpublish

Automatically turns the latest trending news (politics, world, tech, AI) into a
30–45 second YouTube Short and uploads it to the channel.

```
news feeds ──► rank what's trending ──► Claude writes hook + slides + title
     ──► AI voiceover ──► 9:16 carousel video with captions ──► YouTube upload
```

## What each Short looks like

- **Hook first.** Slide 1 carries a big, true, curiosity-driven headline. The
  first spoken line is written to stop the scroll.
- **Carousel slides.** 4–6 bold slides that swipe in, with a segmented progress
  bar at the top (like Instagram stories) so viewers see there is more coming.
- **Word-by-word captions**, with the spoken word highlighted, placed above the
  area the Shorts UI covers.
- **Sources on screen and in the description.** Political stories are written
  neutrally and only from facts in the feeds.
- **AI disclosure** is switched on for every upload (`containsSyntheticMedia`).

## Try it locally (no keys needed)

```bash
pip install -r requirements.txt        # also needs ffmpeg; espeak-ng for offline voice
python -m ytpublish --sample            # renders out/sample-*/short.mp4 + thumbnail.jpg
python -m ytpublish --sample --voice espeak   # if you're offline
```

Other commands:

```bash
python -m ytpublish --list      # show today's trending ranking from the feeds
python -m ytpublish --dry-run   # pick a story, write the script, render; no upload
python -m ytpublish             # the full run, including upload
```

## How the parts fit

| File | Job |
|---|---|
| `ytpublish/news.py` | Reads RSS feeds, groups the same story across outlets, scores by number of outlets and freshness |
| `ytpublish/script.py` | Claude writes the hook, slides, narration, title, description, tags (structured output) |
| `ytpublish/voice.py` | Voiceover per slide with edge-tts (free), falls back to espeak-ng |
| `ytpublish/render.py` | Draws frames with Pillow and encodes with ffmpeg; also makes the thumbnail |
| `ytpublish/upload.py` | YouTube Data API v3 upload |
| `config.yaml` | Feeds, voice, privacy, schedule-related settings |
| `state/published.json` | Stories already used, so nothing is repeated |
| `.github/workflows/publish.yml` | Runs 3 times a day on GitHub Actions |

## One-time setup to publish

1. **Anthropic API key** (writes the scripts): create one at
   https://console.anthropic.com/settings/keys. Save it as the GitHub secret
   `ANTHROPIC_API_KEY`.
2. **Google Cloud project** for YouTube:
   1. https://console.cloud.google.com/ → create a project.
   2. *APIs & Services → Library* → enable **YouTube Data API v3**.
   3. *OAuth consent screen* → External → add yourself as a test user →
      then click **Publish app** ("In production"). Leaving it in *Testing*
      makes the sign-in expire every 7 days.
   4. *Credentials → Create credentials → OAuth client ID → Desktop app* →
      download the JSON as `client_secret.json`.
3. On your computer, run `python scripts/youtube_auth.py client_secret.json`,
   sign in with the Google account that owns the channel, and copy the three
   printed values into GitHub → *Settings → Secrets and variables → Actions*:
   `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN`.
4. In GitHub → *Actions*, run **Publish news Short** once with *dry run* ticked,
   download the artifact and check the video.

### Limits to know about

- **Private until audited.** API projects that Google hasn't audited can only
  upload as *private*. That works as a review queue: you check each Short in
  YouTube Studio and make it public. To publish publicly without review, apply
  for the audit (https://support.google.com/youtube/contact/yt_api_form), then
  set `youtube.privacy: public` in `config.yaml`.
- **Quota.** The default 10,000 units/day allows about 6 uploads a day.
- **Monetisation.** YouTube can demonetise channels whose videos look
  mass-produced or repetitive. Varying topics and reviewing videos before they go
  public helps.
