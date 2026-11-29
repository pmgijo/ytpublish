"""Copyright-free background music and sound effects, synthesised with numpy.

Everything here is generated from scratch, so there is no licensing risk and
no Content ID claim. Then it is mixed under the voice with ducking.
"""
from __future__ import annotations

import numpy as np

SR = 44100


def _env(n: int, attack: float, decay: float) -> np.ndarray:
    t = np.arange(n) / SR
    a = np.clip(t / max(attack, 1e-4), 0, 1)
    return a * np.exp(-t / max(decay, 1e-4))


def _lowpass(x: np.ndarray, cutoff: float) -> np.ndarray:
    """One-pole low-pass filter (vectorised enough for our lengths)."""
    a = np.exp(-2 * np.pi * cutoff / SR)
    from scipy.signal import lfilter  # type: ignore

    return lfilter([1 - a], [1, -a], x)


def _lp(x, cutoff):
    try:
        return _lowpass(x, cutoff)
    except Exception:  # scipy missing: cheap moving-average fallback
        k = max(1, int(SR / cutoff / 2))
        return np.convolve(x, np.ones(k) / k, mode="same")


# ---------- drums & synths ----------
def kick(n=int(0.35 * SR)):
    t = np.arange(n) / SR
    freq = 50 + 110 * np.exp(-t * 30)
    phase = 2 * np.pi * np.cumsum(freq) / SR
    return np.sin(phase) * _env(n, 0.002, 0.16)


def clap(rng, n=int(0.2 * SR)):
    noise = rng.uniform(-1, 1, n)
    return (noise - _lp(noise, 900)) * _env(n, 0.001, 0.06) * 0.6


def hat(rng, n=int(0.05 * SR)):
    noise = rng.uniform(-1, 1, n)
    return (noise - _lp(noise, 6000)) * _env(n, 0.0005, 0.012) * 0.35


def saw(freq, n):
    t = np.arange(n) / SR
    return 2 * ((t * freq) % 1.0) - 1


def note(midi: float) -> float:
    return 440.0 * 2 ** ((midi - 69) / 12)


def music(seconds: float, bpm: float = 122, seed: int = 7) -> np.ndarray:
    """Upbeat news-style loop: Am - F - C - G with four-on-the-floor drums."""
    rng = np.random.default_rng(seed)
    beat = 60 / bpm
    total = int(seconds * SR) + SR
    out = np.zeros(total)
    chords = [(57, 60, 64), (53, 57, 60), (48, 52, 55), (55, 59, 62)]  # Am F C G
    bar = 4 * beat
    k, c = kick(), clap(rng)
    t = 0.0
    bar_i = 0
    while t < seconds + bar:
        root, third, fifth = chords[bar_i % 4]
        s = int(t * SR)
        # Pad chord for the whole bar (soft, filtered saws)
        n = int(bar * SR)
        pad = sum(saw(note(m), n) + saw(note(m) * 1.003, n) for m in (root, third, fifth))
        pad = _lp(pad, 1200) * 0.045 * np.minimum(1, np.arange(n) / (0.3 * SR))
        _add(out, pad, s)
        for b in range(4):
            bs = int((t + b * beat) * SR)
            _add(out, k * 0.9, bs)
            if b in (1, 3):
                _add(out, c, bs)
            for h in range(2):
                _add(out, hat(rng), bs + int(h * beat / 2 * SR))
            # Bass: root on 8ths, octave jump on the off-beat
            for h in range(2):
                bn = int(beat / 2 * SR * 0.9)
                m = root - 24 + (12 if h == 1 else 0)
                bass = _lp(saw(note(m), bn), 500) * _env(bn, 0.005, 0.18) * 0.35
                _add(out, bass, bs + int(h * beat / 2 * SR))
        t += bar
        bar_i += 1
    out = out[: int(seconds * SR)]
    # Fade in/out
    f = int(0.5 * SR)
    out[:f] *= np.linspace(0, 1, f)
    out[-f:] *= np.linspace(1, 0, f)
    return out / (np.abs(out).max() + 1e-9)


def pad(seconds: float, seed: int = 0) -> np.ndarray:
    """Calm, reverent bed: slow sine-pad chords (C - Am - F - G), no drums."""
    rng = np.random.default_rng(seed)
    progressions = [[(48, 55, 64, 67), (45, 52, 60, 64), (41, 48, 57, 60), (43, 50, 59, 62)],
                    [(50, 57, 62, 66), (47, 54, 59, 62), (43, 50, 55, 59), (45, 52, 57, 61)]]
    chords = progressions[int(rng.integers(len(progressions)))]
    bar = 4.0
    total = int(seconds * SR) + SR
    out = np.zeros(total)
    t, i = 0.0, 0
    while t < seconds + bar:
        n = int((bar + 1.5) * SR)  # overlap so chords blend into each other
        x = np.arange(n) / SR
        chord = np.zeros(n)
        for m in chords[i % 4]:
            f = note(m + 12)  # an octave up so it is audible on phone speakers
            chord += np.sin(2 * np.pi * f * x) + 0.3 * np.sin(2 * np.pi * 2 * f * x + 0.5)
            chord += 0.5 * np.sin(2 * np.pi * f * 1.004 * x)  # gentle chorus
        env = np.minimum(1, x / 1.2) * np.minimum(1, (n / SR - x) / 1.5)
        _add(out, chord * env * 0.08, int(t * SR))
        # gentle piano-like arpeggio, one note every half second
        for k in range(8):
            m = chords[i % 4][(k * 2 + k // 4) % 4] + 24
            an = int(1.6 * SR)
            ax = np.arange(an) / SR
            f = note(m)
            tone = np.sin(2 * np.pi * f * ax) + 0.25 * np.sin(2 * np.pi * 2 * f * ax)
            _add(out, tone * np.exp(-ax * 3.0) * np.minimum(1, ax / 0.01) * 0.045, int((t + k * 0.5) * SR))
        # a soft bell note now and then
        if i % 2 == 0:
            bn = int(2.5 * SR)
            bf = note(chords[i % 4][-1] + 12)
            bx = np.arange(bn) / SR
            bell = np.sin(2 * np.pi * bf * bx) * np.exp(-bx * 2.2) * 0.05
            _add(out, bell, int((t + 1.0) * SR))
        t += bar
        i += 1
    out = _lp(out[: int(seconds * SR)], 3000)
    f = int(1.0 * SR)
    out[:f] *= np.linspace(0, 1, f)
    out[-f:] *= np.linspace(1, 0, f)
    return out / (np.abs(out).max() + 1e-9)


# ---------- sound effects ----------
def whoosh(dur=0.45, seed=1):
    rng = np.random.default_rng(seed)
    n = int(dur * SR)
    noise = rng.uniform(-1, 1, n)
    # Sweep: blend a dark and a bright version over time
    dark, bright = _lp(noise, 600), noise - _lp(noise, 2500)
    k = np.linspace(0, 1, n) ** 1.5
    x = dark * (1 - k) + bright * k
    env = np.sin(np.linspace(0, np.pi, n)) ** 2
    return x * env * 1.4


def impact(dur=0.9):
    n = int(dur * SR)
    t = np.arange(n) / SR
    freq = 35 + 90 * np.exp(-t * 12)
    boom = np.sin(2 * np.pi * np.cumsum(freq) / SR) * _env(n, 0.001, 0.35)
    rng = np.random.default_rng(3)
    crack = _lp(rng.uniform(-1, 1, n), 3000) * _env(n, 0.0005, 0.04)
    return boom * 1.0 + crack * 0.6


def pop(freq=1100, dur=0.09):
    n = int(dur * SR)
    t = np.arange(n) / SR
    f = freq * (1 + 0.6 * np.exp(-t * 60))
    return np.sin(2 * np.pi * np.cumsum(f) / SR) * _env(n, 0.001, 0.025) * 0.5


def _add(buf: np.ndarray, x: np.ndarray, start: int) -> None:
    if start >= len(buf):
        return
    end = min(len(buf), start + len(x))
    buf[start:end] += x[: end - start]


def load_track(path, seconds: float, seed: int = 0) -> np.ndarray | None:
    """Decode a music file to mono at SR, cut to `seconds` (looping if short), with fades."""
    import subprocess

    try:
        raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(path), "-ac", "1", "-ar", str(SR),
                              "-f", "f32le", "-"], capture_output=True, check=True).stdout
    except Exception as exc:
        print(f"[music] could not decode {path}: {exc}")
        return None
    x = np.frombuffer(raw, dtype=np.float32).astype(np.float64)
    if len(x) < SR * 5:
        return None
    n = int(seconds * SR)
    rng = np.random.default_rng(seed)
    # Skip a slow intro sometimes, but keep enough track left
    start = int(rng.uniform(0, max(0, len(x) - n) * 0.4)) if len(x) > n else 0
    x = x[start:]
    while len(x) < n:
        x = np.concatenate([x, x])
    x = x[:n]
    f = int(0.4 * SR)
    x[:f] *= np.linspace(0, 1, f)
    x[-int(1.0 * SR):] *= np.linspace(1, 0, int(1.0 * SR))
    return x / (np.abs(x).max() + 1e-9)


def mix(voice: np.ndarray, slide_starts: list[float], total_seconds: float,
        music_db: float = -19, sfx_db: float = -9, track: np.ndarray | None = None,
        duck_depth: float = 0.6) -> np.ndarray:
    """Voice + ducked music + transition SFX. All arrays mono at SR."""
    n = int(total_seconds * SR)
    out = np.zeros(n)
    v = np.zeros(n)
    v[: min(n, len(voice))] = voice[:n]

    # Music ducks by ~8 dB while the voice is speaking
    m = track if track is not None else music(total_seconds)
    if len(m) < n:
        m = np.pad(m, (0, n - len(m)))
    env = _lp(np.abs(v), 8)
    env = env / (env.max() + 1e-9)
    duck = 1 - duck_depth * np.clip(env * 4, 0, 1)
    out += m[:n] * duck * 10 ** (music_db / 20)

    fx = np.zeros(n)
    _add(fx, impact(), 0)
    for i, s in enumerate(slide_starts[1:], 1):
        _add(fx, whoosh(seed=i), max(0, int((s - 0.2) * SR)))
        _add(fx, pop(900 + 120 * (i % 3)), int((s + 0.12) * SR))
    out += fx / (np.abs(fx).max() + 1e-9) * 10 ** (sfx_db / 20)

    out += v
    return out / (np.abs(out).max() + 1e-9) * 0.95
