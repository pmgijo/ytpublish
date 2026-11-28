"""Text to speech. Each slide is voiced separately so slides line up with speech."""
from __future__ import annotations

import asyncio
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

GAP = 0.12  # seconds of silence between slides (short = punchier)
MODEL_DIR = Path(__file__).resolve().parent.parent / "models"
_kokoro = None


@dataclass
class Word:
    text: str
    start: float
    end: float


@dataclass
class SlideTiming:
    start: float
    end: float
    words: list[Word]


def _duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True,
    )
    return float(out.stdout.strip())


def _edge(text: str, out: Path, voice: str, rate: str) -> None:
    import edge_tts

    async def run():
        await edge_tts.Communicate(text, voice, rate=rate).save(str(out))

    asyncio.run(run())


def _kokoro_tts(text: str, out: Path, voice: str, speed: float) -> None:
    """Kokoro: free, open-source (Apache-2.0) neural voice that runs offline on CPU."""
    global _kokoro
    import soundfile as sf
    from kokoro_onnx import Kokoro

    if _kokoro is None:
        model, voices = MODEL_DIR / "kokoro-v1.0.onnx", MODEL_DIR / "voices-v1.0.bin"
        if not model.exists():
            raise RuntimeError("Kokoro model missing: run scripts/get_voice_model.sh")
        _kokoro = Kokoro(str(model), str(voices))
    samples, sr = _kokoro.create(text, voice=voice, speed=speed, lang="en-us")
    sf.write(str(out), samples, sr)


def _espeak(text: str, out: Path) -> None:
    binary = shutil.which("espeak-ng") or shutil.which("espeak")
    if not binary:
        raise RuntimeError("No offline voice: install espeak-ng, or use voice.engine=edge")
    subprocess.run([binary, "-v", "en-us+m3", "-s", "170", "-w", str(out), text], check=True)


def _word_times(text: str, start: float, end: float) -> list[Word]:
    """Spread words across the clip, weighted by length (good enough for captions)."""
    words = text.split()
    weights = [len(re.sub(r"\W", "", w)) + 2 for w in words]
    total = sum(weights) or 1
    t, out = start, []
    for w, wt in zip(words, weights):
        d = (end - start) * wt / total
        out.append(Word(w, t, t + d))
        t += d
    return out


def synthesize(narrations: list[str], workdir: Path, engine: str, voice: str, rate: str,
               kokoro_voice: str = "af_heart", kokoro_speed: float = 1.1):
    workdir.mkdir(parents=True, exist_ok=True)
    clips, timings, t = [], [], 0.0
    for i, text in enumerate(narrations):
        raw = workdir / f"voice_{i}.{'mp3' if engine == 'edge' else 'wav'}"
        if engine == "kokoro":
            _kokoro_tts(text, raw, kokoro_voice, kokoro_speed)
        elif engine == "edge":
            try:
                _edge(text, raw, voice, rate)
            except Exception as exc:
                print(f"[voice] edge-tts failed ({exc}); falling back to espeak")
                raw = raw.with_suffix(".wav")
                _espeak(text, raw)
        else:
            _espeak(text, raw)
        wav = workdir / f"voice_{i}_norm.wav"
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), "-af",
             f"apad=pad_dur={GAP}", "-ar", "44100", "-ac", "1", str(wav)],
            check=True,
        )
        d = _duration(wav)
        speech_end = t + d - GAP
        timings.append(SlideTiming(t, t + d, _word_times(text, t, speech_end)))
        clips.append(wav)
        t += d

    listfile = workdir / "voice_list.txt"
    listfile.write_text("".join(f"file '{c.resolve()}'\n" for c in clips))
    audio = workdir / "voice.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listfile),
         "-ar", "44100", str(audio)],
        check=True,
    )
    return audio, timings
