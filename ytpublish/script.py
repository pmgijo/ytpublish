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


class ShortScript(BaseModel):
    category: str
    hook_line: str = Field(description="The first spoken sentence. Creates curiosity or stakes, and is true.")
    slides: list[Slide] = Field(description="4-6 slides. Slide 1 carries the hook; the last slide wraps up.")
    title: str = Field(description="YouTube title, max 70 chars, no ALL CAPS sentences, ends with #Shorts")
    description: str = Field(description="2-4 sentences summarising the story, then 'Sources:' with outlet names and links")
    tags: list[str] = Field(description="8-15 search tags")
    thumbnail_text: str = Field(description="2-5 punchy words for the cover frame")
    sources: list[str] = Field(description="Outlet names the facts came from")


SYSTEM_PROMPT = """You write scripts for a YouTube Shorts news channel covering politics, world news, tech and AI.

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
    return ShortScript.model_validate(json.loads(Path(path).read_text()))
