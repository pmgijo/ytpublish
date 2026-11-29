"""Turn a story brief into a Short: hook, slides, narration and metadata."""
from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, Field


class Slide(BaseModel):
    kicker: str = Field(description="1-3 word label above the headline, e.g. 'BREAKING', 'WHY IT MATTERS'")
    headline: str = Field(description="Big on-screen text, at most 8 words. Wrap the 1-2 most important words in *asterisks* to colour them.")
    emoji: str = Field(description="One emoji that illustrates this slide, e.g. 🤖 🗳️ 🌍 ⚠️ 💰")
    narration: str = Field(description="What the voice says on this slide: 1-2 short spoken sentences")
    layout: str = Field(description="'headline' (photo + big text), 'stat' (one huge number from the brief), or 'quote' (a short direct quote from the brief)")
    image_query: str = Field(description="2-4 word Wikimedia Commons search for a real photo of the place, building, flag or object on this slide (never a person or a logo), e.g. 'Parliament House Melbourne', 'Australian flag', 'Nvidia GPU'. Empty if nothing concrete.")
    broll_query: str = Field(description="2-3 word stock-footage search for a beautiful generic moving shot that fits this slide, e.g. 'asteroid space', 'ocean waves aerial', 'robot arm factory', 'city night timelapse'. No people's names.")
    stat_value: str = Field(description="For layout 'stat': the number exactly as in the brief, e.g. '52%', '$4.2B', '3x'. Otherwise empty.")
    stat_label: str = Field(description="For 'stat': what the number means, max 6 words. For 'quote': who said it. Otherwise empty.")


class ShortScript(BaseModel):
    category: str
    hook_line: str = Field(description="The first spoken sentence. Creates curiosity or stakes, and is true.")
    slides: list[Slide] = Field(description="4-6 slides. Slide 1 carries the hook; the last slide wraps up.")
    title: str = Field(description="YouTube title, max 70 chars, no ALL CAPS sentences, ends with #Shorts")
    description: str = Field(description="2-4 sentences summarising the story, then 'Sources:' with outlet names and links")
    tags: list[str] = Field(description="8-15 search tags")
    thumbnail_text: str = Field(description="2-5 punchy words for the cover frame")
    sources: list[str] = Field(description="Outlet names the facts came from")


SYSTEM_PROMPT = """You write scripts for a YouTube Shorts channel about the most interesting things happening
in the world: science, space, nature, amazing discoveries, records, inventions, tech and AI.
The tone is curious, upbeat and "wow", never alarmist.

Every Short is 30-45 seconds when read aloud (about 85-110 words of narration in total).

The hook is everything. The first line must make a scroller stop: lead with the most surprising
true fact, the stakes for the viewer, or an open question the video answers. Good hook patterns:
a striking number, "X just did Y, and here's why it matters", a direct question.

Hard rules, because the channel must stay trustworthy and monetisable:
- Use ONLY facts present in the brief. Never invent numbers, quotes, names or outcomes.
- If sources disagree or something is unconfirmed, say so ("reportedly", "according to").
- Politics: neutral and balanced. Describe what happened and what each side says. No opinions,
  no loaded words, no predictions presented as fact.
- No misleading clickbait: the title and hook must be delivered on by the video.
- Credit the outlets in narration once (e.g. "according to the BBC") and in the description.
- Plain spoken English, short sentences, no emojis in narration.
- The last slide ends with a short call to follow for daily updates.

Visual variety: mix layouts. Use 'stat' only for a number that appears in the brief, and
'quote' only for words the brief actually quotes. Give every slide an image_query naming
something real and specific: a named place, building, flag, landmark, product or object.
Do not search for photos of people or for logos; show the place, object or scene the story is about instead.

Pacing: every slide must earn its place. Short punchy sentences, a new fact on each slide,
and a "why it matters to you" beat before the end. No filler like "in today's video".
"""


def write_script(brief: str, model: str, effort: str, target_seconds: int) -> ShortScript:
    import anthropic

    client = anthropic.Anthropic()
    response = client.beta.messages.parse(
        model=model,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": effort},
        system=SYSTEM_PROMPT,
        messages=[
            {
                "role": "user",
                "content": f"Target length: about {target_seconds} seconds.\n\nNews brief:\n{brief}",
            }
        ],
        output_format=ShortScript,
    )
    if response.stop_reason == "refusal" or response.parsed_output is None:
        raise RuntimeError(f"Script generation stopped: {response.stop_reason}")
    return response.parsed_output


def load_script(path: str | Path) -> ShortScript:
    data = json.loads(Path(path).read_text())
    for s in data.get("slides", []):
        s.setdefault("layout", "headline")
        for k in ("image_query", "broll_query", "stat_value", "stat_label"):
            s.setdefault(k, "")
    return ShortScript.model_validate(data)


class StoryPick(BaseModel):
    order: list[int] = Field(description="Numbers of the suitable stories, best first. Leave out unsuitable ones.")


PICK_PROMPT = """You choose stories for a YouTube Shorts channel about the most interesting things
happening in the world: science, space, nature and animals, amazing discoveries, records,
inventions, tech and AI.

Pick stories that make a viewer stop scrolling and think "wow, I didn't know that": surprising
discoveries, space missions and sky events, strange or record-breaking things, clever inventions,
remarkable animals, uplifting achievements, and big tech or AI launches.

Never pick sensitive stories: politics, elections, wars, crime, violence, deaths, disasters with
victims, health scares, religion, or anything divisive or upsetting. Also skip stories that are
mainly about one individual person (scandals, celebrities, feuds).

Reply with the numbers of the suitable stories, most clickable first. Leaving stories out is fine."""


def choose_stories(titles: list[str], model: str) -> list[int]:
    """Return indexes into `titles`, best first, leaving out person-centred stories."""
    import anthropic

    listing = "\n".join(f"{i}. {t}" for i, t in enumerate(titles))
    response = anthropic.Anthropic().messages.parse(
        model=model, max_tokens=1000, system=PICK_PROMPT,
        messages=[{"role": "user", "content": listing}], output_format=StoryPick,
    )
    picks = response.parsed_output.order if response.parsed_output else []
    return [i for i in dict.fromkeys(picks) if 0 <= i < len(titles)]
