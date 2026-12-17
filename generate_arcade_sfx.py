"""Generate a bombastic Arcade x Duolingo SFX preview pack into ``sfx/``.

Run from oamp-gamev3_feature:
    python generate_arcade_sfx.py
"""

from __future__ import annotations

import math
import wave
from pathlib import Path

import numpy as np

SR = 44100
SFX_DIR = Path(__file__).resolve().parent / "sfx"


# ── Stereo & mixing helpers ──────────────────────────────────────────────────

def _pan_gains(pan: float) -> tuple[float, float]:
    """Equal-power stereo pan in [-1.0 (L), +1.0 (R)]."""
    p = max(-1.0, min(1.0, pan))
    angle = (p + 1.0) * math.pi / 4.0
    return math.cos(angle), math.sin(angle)


def _to_stereo(mono: np.ndarray, pan: float = 0.0) -> np.ndarray:
    l_gain, r_gain = _pan_gains(pan)
    out = np.empty((len(mono), 2), dtype=np.float64)
    out[:, 0] = mono * l_gain
    out[:, 1] = mono * r_gain
    return out


def _env_ad(n: int, atk_sec: float = 0.003, dec_sec: float = 0.15) -> np.ndarray:
    t = np.arange(n, dtype=np.float64) / SR
    atk_n = max(1, int(atk_sec * SR))
    env = np.exp(-t / max(1e-4, dec_sec))
    if atk_n < n:
        env[:atk_n] *= np.linspace(0.0, 1.0, atk_n)
    fade_n = min(n, int(0.012 * SR))
    if fade_n > 1:
        env[-fade_n:] *= np.linspace(1.0, 0.0, fade_n)
    return env


def mix_into(buf: np.ndarray, clip: np.ndarray, offset_sec: float) -> None:
    """Overlay a stereo clip into ``buf`` at ``offset_sec`` with bounds checks."""
    start = int(round(offset_sec * SR))
    if start >= len(buf) or start + len(clip) <= 0:
        return
    clip_start = max(0, -start)
    buf_start = max(0, start)
    length = min(len(buf) - buf_start, len(clip) - clip_start)
    if length > 0:
        buf[buf_start:buf_start + length] += clip[clip_start:clip_start + length]


def make_buffer(dur_sec: float) -> np.ndarray:
    return np.zeros((max(1, int(round(dur_sec * SR))), 2), dtype=np.float64)


def add_arena_reverb(buf: np.ndarray, wet: float = 0.22) -> np.ndarray:
    """Lightweight deterministic multi-tap stereo reverb for stadium size."""
    if wet <= 0.0:
        return buf
    taps = (
        (0.019, 0.55, 0.25),
        (0.031, 0.45, -0.30),
        (0.047, 0.36, 0.35),
        (0.067, 0.28, -0.35),
        (0.089, 0.21, 0.25),
        (0.113, 0.15, -0.20),
    )
    tail = np.zeros_like(buf)
    for delay_sec, gain, cross in taps:
        d = int(round(delay_sec * SR))
        if d >= len(buf):
            continue
        delayed = buf[:-d]
        if cross >= 0:
            tail[d:, 0] += delayed[:, 0] * gain + delayed[:, 1] * (gain * cross)
            tail[d:, 1] += delayed[:, 1] * gain
        else:
            tail[d:, 0] += delayed[:, 0] * gain
            tail[d:, 1] += delayed[:, 1] * gain + delayed[:, 0] * (gain * -cross)
    # Gentle high-frequency damping via 3-tap moving average
    kernel = np.array([0.25, 0.5, 0.25], dtype=np.float64)
    tail[:, 0] = np.convolve(tail[:, 0], kernel, mode="same")
    tail[:, 1] = np.convolve(tail[:, 1], kernel, mode="same")
    return buf + tail * wet


# ── Core & bombastic synth primitives ────────────────────────────────────────

def marimba(freq: float, dur: float, vol: float = 0.5, pan: float = 0.0) -> np.ndarray:
    """Warm, bouncy marimba with mallet transient and slight upward pitch-bend."""
    n = max(1, int(round(dur * SR)))
    t = np.arange(n, dtype=np.float64) / SR
    freq_inst = freq * (1.0 - 0.025 * np.exp(-t / 0.008))
    phase = 2.0 * math.pi * np.cumsum(freq_inst) / SR
    body = (
        np.sin(phase) * np.exp(-t / max(0.04, dur * 0.36))
        + 0.28 * np.sin(phase * 4.0) * np.exp(-t / max(0.012, dur * 0.08))
        + 0.12 * np.sin(phase * 2.0) * np.exp(-t / max(0.025, dur * 0.18))
    )
    mallet_n = min(n, int(0.004 * SR))
    if mallet_n > 1:
        body[:mallet_n] += (
            0.25 * np.sin(2.0 * math.pi * (freq * 2.5) * t[:mallet_n])
            * np.linspace(1.0, 0.0, mallet_n)
        )
    env = _env_ad(n, atk_sec=0.0025, dec_sec=max(0.05, dur * 0.48))
    return _to_stereo(body * env * vol, pan=pan)


def bell(freq: float, dur: float, vol: float = 0.4, pan: float = 0.0) -> np.ndarray:
    """Bright glockenspiel/sparkle with decaying upper partials."""
    n = max(1, int(round(dur * SR)))
    t = np.arange(n, dtype=np.float64) / SR
    partials = (
        (1.0, 1.00, 0.45),
        (2.0, 0.45, 0.26),
        (2.756, 0.24, 0.15),
        (4.0, 0.16, 0.09),
    )
    sig = np.zeros(n, dtype=np.float64)
    for ratio, amp, dec_ratio in partials:
        dec = max(0.015, dur * dec_ratio)
        sig += amp * np.sin(2.0 * math.pi * (freq * ratio) * t) * np.exp(-t / dec)
    atk_n = min(n, int(0.002 * SR))
    if atk_n > 1:
        sig[:atk_n] *= np.linspace(0.0, 1.0, atk_n)
    fade_n = min(n, int(0.015 * SR))
    if fade_n > 1:
        sig[-fade_n:] *= np.linspace(1.0, 0.0, fade_n)
    return _to_stereo(sig * vol, pan=pan)


def pop(f0: float, f1: float, dur: float, vol: float = 0.45, pan: float = 0.0) -> np.ndarray:
    """Crisp pitch-gliding UI pop."""
    n = max(1, int(round(dur * SR)))
    t = np.arange(n, dtype=np.float64) / SR
    u = t / max(1e-4, dur)
    freq_inst = f0 + (f1 - f0) * (1.0 - np.exp(-u * 4.5))
    phase = 2.0 * math.pi * np.cumsum(freq_inst) / SR
    sig = 0.78 * np.sin(phase) + 0.22 * (2.0 / math.pi) * np.arcsin(np.sin(phase))
    env = _env_ad(n, atk_sec=0.002, dec_sec=max(0.02, dur * 0.42))
    return _to_stereo(sig * env * vol, pan=pan)


def supersaw_brass(
    freq: float,
    dur: float,
    vol: float = 0.5,
    pan: float = 0.0,
    detune: float = 0.008,
    bright: float = 1.0,
) -> np.ndarray:
    """5-voice detuned additive sawtooth brass stab/pad for huge arcade impact."""
    n = max(1, int(round(dur * SR)))
    t = np.arange(n, dtype=np.float64) / SR
    # Brassy pitch-scoop at attack
    scoop = 1.0 - 0.03 * np.exp(-t / 0.015)
    detune_offsets = (-2.0 * detune, -detune, 0.0, detune, 2.0 * detune)
    pan_spread = (-0.35, -0.18, 0.0, 0.18, 0.35)
    out = np.zeros((n, 2), dtype=np.float64)

    max_h = max(4, min(12, int((SR * 0.4) / max(40.0, freq))))
    for d_off, p_off in zip(detune_offsets, pan_spread):
        f_voice = freq * (1.0 + d_off) * scoop
        phase = 2.0 * math.pi * np.cumsum(f_voice) / SR
        voice = np.zeros(n, dtype=np.float64)
        for h in range(1, max_h + 1):
            # Brighter harmonics decay slightly over time like a brass filter sweep
            h_amp = (1.0 / (h ** 0.88)) * (1.0 if h <= 3 else bright)
            h_dec = np.exp(-t / max(0.06, dur * (0.95 / (1.0 + 0.14 * h))))
            voice += h_amp * np.sin(phase * h) * h_dec
        voice /= len(detune_offsets)
        out += _to_stereo(voice, pan=max(-1.0, min(1.0, pan + p_off)))

    env = np.ones(n, dtype=np.float64)
    atk_n = min(n, int(0.008 * SR))
    if atk_n > 1:
        env[:atk_n] = np.linspace(0.0, 1.0, atk_n)
    rel_n = min(n, int(max(0.05, dur * 0.32) * SR))
    if rel_n > 1:
        env[-rel_n:] *= np.linspace(1.0, 0.0, rel_n) ** 1.4
    return out * env[:, None] * vol


def fm_metallic(
    carrier: float,
    mod_ratio: float,
    mod_index: float,
    dur: float,
    vol: float = 0.45,
    pan: float = 0.0,
) -> np.ndarray:
    """FM metallic synth for katana slashes, hit-sparks, and crystal shatters."""
    n = max(1, int(round(dur * SR)))
    t = np.arange(n, dtype=np.float64) / SR
    mod_env = mod_index * np.exp(-t / max(0.01, dur * 0.28))
    mod = mod_env * np.sin(2.0 * math.pi * (carrier * mod_ratio) * t)
    sig = np.sin(2.0 * math.pi * carrier * t + mod)
    env = _env_ad(n, atk_sec=0.0015, dec_sec=max(0.02, dur * 0.36))
    return _to_stereo(sig * env * vol, pan=pan)


def heavy_impact(
    dur: float = 0.36,
    f_start: float = 260.0,
    f_end: float = 34.0,
    drive: float = 4.5,
    vol: float = 0.9,
) -> np.ndarray:
    """Hard-saturated 808/sub-bass slam + mid crunch + transient click."""
    n = max(1, int(round(dur * SR)))
    t = np.arange(n, dtype=np.float64) / SR
    freq_inst = f_end + (f_start - f_end) * np.exp(-t / 0.024)
    phase = 2.0 * math.pi * np.cumsum(freq_inst) / SR
    sub = np.tanh(drive * np.sin(phase)) * np.exp(-t / max(0.04, dur * 0.36))

    rng = np.random.default_rng(777)
    crunch = rng.uniform(-1.0, 1.0, n)
    crunch = np.convolve(crunch, np.ones(6) / 6.0, mode="same")
    crunch *= np.exp(-t / 0.028) * 0.65

    click = np.sin(2.0 * math.pi * 1650.0 * t) * np.exp(-t / 0.0035) * 0.55
    sig = (sub + crunch + click) * vol
    fade_n = min(n, int(0.018 * SR))
    if fade_n > 1:
        sig[-fade_n:] *= np.linspace(1.0, 0.0, fade_n)
    return _to_stereo(sig, pan=0.0)


def noise_burst(
    dur: float,
    seed: int,
    *,
    highpass: bool = False,
    lowpass_window: int = 1,
    vol: float = 0.3,
    pan: float = 0.0,
) -> np.ndarray:
    """Deterministic filtered noise burst."""
    n = max(1, int(round(dur * SR)))
    rng = np.random.default_rng(seed)
    noise = rng.uniform(-1.0, 1.0, n)
    if lowpass_window > 1:
        noise = np.convolve(noise, np.ones(lowpass_window) / lowpass_window, mode="same")
    if highpass:
        noise = np.diff(noise, prepend=noise[0])
    peak = np.max(np.abs(noise)) or 1.0
    return _to_stereo((noise / peak) * vol, pan=pan)


def swept_whoosh(
    dur: float,
    f_start: float,
    f_end: float,
    seed: int,
    vol: float = 0.55,
    pan_start: float = 0.0,
    pan_end: float = 0.0,
) -> np.ndarray:
    """Stereo-panning swept noise + resonant tone whoosh."""
    n = max(1, int(round(dur * SR)))
    t = np.arange(n, dtype=np.float64) / SR
    u = t / max(1e-4, dur)
    rng = np.random.default_rng(seed)
    raw = rng.uniform(-1.0, 1.0, n)
    raw = np.convolve(raw, np.ones(8) / 8.0, mode="same")

    freq = f_start * ((f_end / max(20.0, f_start)) ** u)
    phase = 2.0 * math.pi * np.cumsum(freq) / SR
    carrier = np.sin(phase)
    # AM + narrow resonant sweep gives a sharp, slicing whoosh
    sig = (0.65 * raw * (0.4 + 0.6 * carrier) + 0.35 * carrier)
    env = np.sin(math.pi * u) ** 0.75
    sig *= env * vol

    pan = pan_start + (pan_end - pan_start) * u
    angle = (np.clip(pan, -1.0, 1.0) + 1.0) * (math.pi / 4.0)
    out = np.empty((n, 2), dtype=np.float64)
    out[:, 0] = sig * np.cos(angle)
    out[:, 1] = sig * np.sin(angle)
    return out


def cymbal_crash(dur: float, seed: int, vol: float = 0.45) -> np.ndarray:
    """Inharmonic FM metallic cluster + airy high-passed sizzle."""
    n = max(1, int(round(dur * SR)))
    t = np.arange(n, dtype=np.float64) / SR
    ratios = (1.0, 1.483, 1.932, 2.546, 3.178, 4.11)
    metal = np.zeros(n, dtype=np.float64)
    for r in ratios:
        metal += np.sin(2.0 * math.pi * (420.0 * r) * t + 2.2 * np.sin(2.0 * math.pi * 680.0 * r * t))
    metal /= len(ratios)
    metal *= np.exp(-t / max(0.05, dur * 0.25))

    sizzle = noise_burst(dur, seed=seed, highpass=True, lowpass_window=2, vol=1.0)[:, 0]
    sizzle *= np.exp(-t / max(0.08, dur * 0.38))
    combined = (0.42 * metal + 0.58 * sizzle) * vol
    atk_n = min(n, int(0.004 * SR))
    if atk_n > 1:
        combined[:atk_n] *= np.linspace(0.0, 1.0, atk_n)
    fade_n = min(n, int(0.04 * SR))
    if fade_n > 1:
        combined[-fade_n:] *= np.linspace(1.0, 0.0, fade_n)
    return _to_stereo(combined, pan=0.0)


def taiko_drum(freq: float, dur: float, vol: float = 0.75, pan: float = 0.0) -> np.ndarray:
    """Big arena taiko/tom drum with pitch drop and skin slap."""
    n = max(1, int(round(dur * SR)))
    t = np.arange(n, dtype=np.float64) / SR
    freq_inst = freq + (freq * 0.85) * np.exp(-t / 0.018)
    phase = 2.0 * math.pi * np.cumsum(freq_inst) / SR
    body = np.tanh(1.8 * np.sin(phase)) * np.exp(-t / max(0.05, dur * 0.35))
    slap = noise_burst(dur, seed=int(freq) + 13, highpass=False, lowpass_window=10, vol=0.45)[:, 0]
    slap *= np.exp(-t / 0.016)
    env = _env_ad(n, atk_sec=0.002, dec_sec=max(0.06, dur * 0.55))
    return _to_stereo((body + slap) * env * vol, pan=pan)


def write_wav(
    path: Path,
    stereo_buf: np.ndarray,
    sr: int = SR,
    drive: float = 1.45,
    peak_target: float = 0.96,
) -> tuple[float, float, float]:
    """Warm-compress, normalize peak, and write 16-bit PCM stereo WAV."""
    warm = np.tanh(stereo_buf * drive)
    peak = float(np.max(np.abs(warm)))
    if peak > 1e-6:
        warm = warm * (peak_target / peak)
    rms = float(np.sqrt(np.mean(warm ** 2)))
    pcm = np.clip(warm * 32767.0, -32768, 32767).astype("<i2")

    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return len(stereo_buf) / sr, float(np.max(np.abs(warm))), rms


# ── 12 Bombastic Arcade SFX designs ──────────────────────────────────────────

def sfx_01_windup() -> np.ndarray:
    dur = 0.35
    buf = make_buffer(dur)
    t = np.arange(len(buf), dtype=np.float64) / SR
    u = t / dur
    mix_into(buf, swept_whoosh(dur, 180.0, 1400.0, seed=101, vol=0.60, pan_start=-0.5, pan_end=0.5), 0.0)

    # Accelerating rising sawtooth tension 220 -> 1100 Hz
    freq = 220.0 * ((1100.0 / 220.0) ** (u ** 1.4))
    phase = 2.0 * math.pi * np.cumsum(freq) / SR
    saw = (0.65 * np.sin(phase) + 0.35 * np.sin(phase * 2.0) + 0.20 * np.sin(phase * 3.0))
    saw *= (u ** 1.2) * 0.42
    mix_into(buf, _to_stereo(saw), 0.0)

    # Pulsing sub-heartbeat + final metallic charge glint
    mix_into(buf, taiko_drum(85.0, 0.14, vol=0.45), 0.04)
    mix_into(buf, taiko_drum(105.0, 0.14, vol=0.55), 0.18)
    mix_into(buf, fm_metallic(1760.0, 1.41, 4.0, 0.16, vol=0.35, pan=0.2), 0.20)
    return add_arena_reverb(buf, wet=0.14)


def sfx_02_impact_win() -> np.ndarray:
    """VISCERAL CRITICAL ATTACK: katana slash + heavy slam + heroic brass stab."""
    buf = make_buffer(0.72)
    # 0.00s: Razor katana/energy slash sweeping L -> R
    mix_into(buf, swept_whoosh(0.18, 900.0, 4200.0, seed=202, vol=0.75, pan_start=-0.85, pan_end=0.85), 0.0)
    mix_into(buf, fm_metallic(1800.0, 1.414, 6.5, 0.24, vol=0.52, pan=-0.25), 0.0)
    mix_into(buf, fm_metallic(2400.0, 1.732, 5.0, 0.22, vol=0.42, pan=0.30), 0.02)

    # 0.04s: Massive Smash-Bros critical hit + crunch
    mix_into(buf, heavy_impact(0.38, f_start=280.0, f_end=34.0, drive=5.0, vol=1.05), 0.035)
    mix_into(buf, fm_metallic(3100.0, 2.23, 7.0, 0.18, vol=0.38, pan=0.0), 0.04)

    # 0.06s: Heroic supersaw brass power stab (C4 + G4 + C5 + E5)
    for freq, pan, v in ((261.63, -0.25, 0.46), (392.00, 0.25, 0.44), (523.25, -0.15, 0.48), (659.25, 0.15, 0.42)):
        mix_into(buf, supersaw_brass(freq, 0.56, vol=v, pan=pan, detune=0.009, bright=1.15), 0.055)

    # Bright octave bell sparkle on top
    mix_into(buf, bell(1046.50, 0.48, vol=0.40, pan=-0.3), 0.06)
    mix_into(buf, bell(1567.98, 0.50, vol=0.38, pan=0.3), 0.08)
    return add_arena_reverb(buf, wet=0.25)


def sfx_03_impact_lose() -> np.ndarray:
    """DRAMATIC KO / SHIELD-BREAK / DEATH: lethal blow + glass shatter + power-down dive."""
    buf = make_buffer(0.88)
    # 0.00s: Brutal lethal blow
    mix_into(buf, heavy_impact(0.42, f_start=220.0, f_end=28.0, drive=5.5, vol=1.05), 0.0)
    mix_into(buf, noise_burst(0.16, seed=301, highpass=True, lowpass_window=2, vol=0.65, pan=0.0), 0.0)

    # 0.03s-0.32s: 10 dense staggered crystalline shield-break / glass shatter shards
    rng = np.random.default_rng(303)
    for idx in range(10):
        offset = 0.025 + idx * 0.028
        fc = float(rng.uniform(2100.0, 7500.0))
        pan = -0.75 + 1.5 * (idx % 2) * 0.8 + float(rng.uniform(-0.2, 0.2))
        mix_into(buf, fm_metallic(fc, 1.618, 8.5, 0.14, vol=0.34, pan=pan), offset)
        if idx % 2 == 0:
            crack = noise_burst(0.055, seed=320 + idx, highpass=True, lowpass_window=1, vol=0.40, pan=pan)
            t_c = np.arange(len(crack), dtype=np.float64) / SR
            crack *= np.exp(-t_c / 0.010)[:, None]
            mix_into(buf, crack, offset)

    # 0.06s-0.78s: Arcade KO power-down death dive (D3 -> F1, 293 Hz -> 43 Hz)
    dive_dur = 0.72
    n_d = int(round(dive_dur * SR))
    t_d = np.arange(n_d, dtype=np.float64) / SR
    u_d = t_d / dive_dur
    f_dive = 293.66 * ((43.65 / 293.66) ** (u_d ** 0.85))
    ph_d = 2.0 * math.pi * np.cumsum(f_dive) / SR
    dive = np.tanh(2.4 * (0.7 * np.sin(ph_d) + 0.45 * np.sin(ph_d * 2.0) + 0.25 * np.sin(ph_d * 3.0)))
    dive *= np.exp(-t_d / 0.42) * (1.0 - u_d ** 3) * 0.55
    mix_into(buf, _to_stereo(dive, pan=0.0), 0.06)

    # Ominous dissonant tritone brass sting (F#3 + C4)
    mix_into(buf, supersaw_brass(185.00, 0.65, vol=0.36, pan=-0.30, bright=0.85), 0.08)
    mix_into(buf, supersaw_brass(261.63, 0.65, vol=0.34, pan=0.30, bright=0.85), 0.08)
    return add_arena_reverb(buf, wet=0.28)


def sfx_04_coin_1() -> np.ndarray:
    """BOMBASTIC POINT CAPTURE: sub-thump + brass power stab + bold golden bell stack."""
    buf = make_buffer(0.54)
    mix_into(buf, heavy_impact(0.16, f_start=200.0, f_end=48.0, drive=3.5, vol=0.75), 0.0)
    mix_into(buf, fm_metallic(2093.0, 2.0, 4.2, 0.18, vol=0.42, pan=-0.25), 0.0)
    mix_into(buf, pop(520.0, 1046.5, 0.08, vol=0.38, pan=0.0), 0.0)

    for freq, pan, v in ((523.25, -0.25, 0.42), (783.99, 0.25, 0.40), (1046.50, 0.0, 0.36)):
        mix_into(buf, supersaw_brass(freq, 0.34, vol=v, pan=pan, bright=1.15), 0.01)

    for freq, pan in ((1046.50, -0.22), (1567.98, 0.22)):
        mix_into(buf, marimba(freq, 0.22, vol=0.48, pan=pan), 0.0)
        mix_into(buf, bell(freq, 0.28, vol=0.42, pan=pan), 0.0)

    for freq, pan in ((1318.51, -0.18), (2093.00, 0.24)):
        mix_into(buf, marimba(freq, 0.34, vol=0.52, pan=pan), 0.07)
        mix_into(buf, bell(freq, 0.40, vol=0.50, pan=pan), 0.07)
    mix_into(buf, bell(3135.96, 0.30, vol=0.24, pan=0.30), 0.095)
    return add_arena_reverb(buf, wet=0.20)


def sfx_05_coin_2_double() -> np.ndarray:
    """DOUBLE STRIKE ARCADE SLAM: two heavy escalating slams (BAM - BAAAAM!!)."""
    buf = make_buffer(0.72)
    # Hit 1 (0.00s): Punchy taiko + sub slam + E4/B4/E5 brass stab + metallic glint
    mix_into(buf, taiko_drum(135.0, 0.20, vol=0.90), 0.0)
    mix_into(buf, heavy_impact(0.18, f_start=220.0, f_end=46.0, drive=4.0, vol=0.80), 0.0)
    mix_into(buf, fm_metallic(1661.22, 1.414, 5.0, 0.16, vol=0.38, pan=-0.25), 0.0)
    for freq, pan in ((329.63, -0.30), (493.88, 0.0), (659.25, 0.30)):
        mix_into(buf, supersaw_brass(freq, 0.18, vol=0.42, pan=pan, bright=1.12), 0.005)

    # Hit 2 (0.14s): Bigger, higher slam + cymbal + massive E major brass chord + golden bell
    mix_into(buf, heavy_impact(0.32, f_start=260.0, f_end=38.0, drive=4.8, vol=1.00), 0.14)
    mix_into(buf, cymbal_crash(0.50, seed=505, vol=0.40), 0.14)
    for freq, pan, v in (
        (415.30, -0.35, 0.42),  # G#4
        (493.88, -0.12, 0.42),  # B4
        (659.25, 0.12, 0.46),   # E5
        (987.77, 0.35, 0.40),   # B5
    ):
        mix_into(buf, supersaw_brass(freq, 0.50, vol=v, pan=pan, detune=0.009, bright=1.20), 0.145)
    mix_into(buf, bell(1318.51, 0.44, vol=0.44, pan=-0.25), 0.145)
    mix_into(buf, bell(1975.53, 0.46, vol=0.42, pan=0.25), 0.155)
    return add_arena_reverb(buf, wet=0.24)


def sfx_06_combo_streak() -> np.ndarray:
    buf = make_buffer(0.78)
    mix_into(buf, heavy_impact(0.18, f_start=180.0, f_end=48.0, drive=3.0, vol=0.55), 0.0)
    mix_into(buf, swept_whoosh(0.32, 400.0, 3200.0, seed=606, vol=0.45, pan_start=-0.5, pan_end=0.5), 0.02)
    notes = (
        (523.25, 0.00, -0.40),
        (659.25, 0.055, -0.20),
        (783.99, 0.110, 0.00),
        (987.77, 0.165, 0.20),
        (1174.66, 0.220, 0.35),
        (1567.98, 0.280, 0.00),
    )
    for idx, (freq, offset, pan) in enumerate(notes):
        dur = 0.42 if idx == 5 else 0.22
        mix_into(buf, supersaw_brass(freq, dur, vol=0.28, pan=pan, bright=1.1), offset)
        mix_into(buf, bell(freq * 2.0 if idx < 5 else freq, dur, vol=0.34, pan=pan), offset)
    return add_arena_reverb(buf, wet=0.20)


def sfx_07_round_card() -> np.ndarray:
    buf = make_buffer(0.38)
    mix_into(buf, swept_whoosh(0.10, 300.0, 1600.0, seed=707, vol=0.45, pan_start=-0.6, pan_end=0.0), 0.0)
    mix_into(buf, taiko_drum(110.0, 0.26, vol=0.80), 0.05)
    mix_into(buf, supersaw_brass(392.00, 0.24, vol=0.38, pan=-0.2), 0.06)
    mix_into(buf, supersaw_brass(587.33, 0.24, vol=0.36, pan=0.2), 0.06)
    mix_into(buf, pop(360.0, 780.0, 0.14, vol=0.36), 0.06)
    return add_arena_reverb(buf, wet=0.18)


def sfx_08_ready() -> np.ndarray:
    buf = make_buffer(0.36)
    mix_into(buf, taiko_drum(130.0, 0.28, vol=0.80), 0.0)
    mix_into(buf, supersaw_brass(261.63, 0.32, vol=0.72, pan=-0.22, bright=1.1), 0.005)
    mix_into(buf, supersaw_brass(523.25, 0.32, vol=0.58, pan=0.22, bright=1.1), 0.005)
    mix_into(buf, marimba(523.25, 0.28, vol=0.75, pan=0.0), 0.005)
    return add_arena_reverb(buf, wet=0.22)


def sfx_09_set() -> np.ndarray:
    buf = make_buffer(0.36)
    mix_into(buf, taiko_drum(165.0, 0.28, vol=0.82), 0.0)
    mix_into(buf, supersaw_brass(329.63, 0.32, vol=0.74, pan=0.22, bright=1.15), 0.005)
    mix_into(buf, supersaw_brass(659.25, 0.32, vol=0.60, pan=-0.22, bright=1.15), 0.005)
    mix_into(buf, marimba(659.25, 0.28, vol=0.72, pan=0.0), 0.005)
    mix_into(buf, bell(1318.51, 0.26, vol=0.38, pan=0.0), 0.005)
    return add_arena_reverb(buf, wet=0.22)


def sfx_10_go() -> np.ndarray:
    buf = make_buffer(0.82)
    mix_into(buf, heavy_impact(0.34, f_start=240.0, f_end=38.0, drive=4.5, vol=0.95), 0.0)
    mix_into(buf, swept_whoosh(0.18, 500.0, 4800.0, seed=1010, vol=0.60, pan_start=-0.5, pan_end=0.5), 0.0)
    mix_into(buf, cymbal_crash(0.72, seed=1011, vol=0.58), 0.01)

    chord = ((392.00, -0.35), (493.88, -0.15), (587.33, 0.15), (783.99, 0.35), (1174.66, 0.0))
    for idx, (freq, pan) in enumerate(chord):
        mix_into(buf, supersaw_brass(freq, 0.72, vol=0.56, pan=pan, detune=0.01, bright=1.2), 0.005 + idx * 0.006)
        mix_into(buf, bell(freq * 2.0 if freq < 900 else freq, 0.62, vol=0.38, pan=pan), 0.005 + idx * 0.006)
    return add_arena_reverb(buf, wet=0.26)


def sfx_11_match_win_fanfare() -> np.ndarray:
    """ULTRA BOMBASTIS CHAMPION FANFARE: taiko roll -> massive Cmaj9 brass + fireworks."""
    buf = make_buffer(2.85)
    # 0.00-0.38s: Accelerating taiko roll + blazing brass/bell run
    run = (523.25, 587.33, 659.25, 783.99, 880.00, 1046.50)
    for idx, freq in enumerate(run):
        offset = idx * 0.062
        pan = -0.50 + 0.20 * idx
        mix_into(buf, taiko_drum(110.0 + idx * 14.0, 0.14, vol=0.55 + idx * 0.04, pan=pan * 0.5), offset)
        mix_into(buf, supersaw_brass(freq, 0.20, vol=0.32, pan=pan), offset)
        mix_into(buf, bell(freq, 0.24, vol=0.26, pan=pan), offset)

    # 0.40s: HUGE stadium impact + cymbal crash + Cmaj9 supersaw brass fanfare
    chord_t = 0.40
    mix_into(buf, heavy_impact(0.45, f_start=260.0, f_end=32.0, drive=4.5, vol=0.95), chord_t)
    mix_into(buf, cymbal_crash(1.50, seed=1111, vol=0.48), chord_t)

    cmaj9 = (
        (130.81, 0.00, 0.40),   # C3 bass
        (261.63, -0.35, 0.36),  # C4
        (392.00, 0.35, 0.34),   # G4
        (659.25, -0.25, 0.36),  # E5
        (987.77, 0.25, 0.30),   # B5
        (1174.66, -0.15, 0.32), # D6
        (1567.98, 0.15, 0.32),  # G6
    )
    for idx, (freq, pan, v) in enumerate(cmaj9):
        mix_into(buf, supersaw_brass(freq, 1.85, vol=v, pan=pan, detune=0.01, bright=1.15), chord_t + idx * 0.008)
        if freq >= 500:
            mix_into(buf, bell(freq, 1.75, vol=v * 0.65, pan=pan), chord_t + idx * 0.008)

    # Triumphant rhythmic double-hit at 1.10s & 1.32s (G5 -> C6!)
    for hit_t, f_hit in ((1.10, 783.99), (1.32, 1046.50)):
        mix_into(buf, taiko_drum(130.0, 0.25, vol=0.72), hit_t)
        mix_into(buf, supersaw_brass(f_hit, 0.65, vol=0.44, pan=0.0, bright=1.2), hit_t)
        mix_into(buf, bell(f_hit * 2.0, 0.70, vol=0.34, pan=0.0), hit_t)

    # 10 festive firework / confetti cannon pops across stereo L/R
    confetti = (
        (0.45, -0.75), (0.58, 0.70), (0.72, -0.50), (0.86, 0.55), (1.00, -0.65),
        (1.18, 0.65), (1.38, -0.45), (1.56, 0.50), (1.76, -0.35), (1.96, 0.35),
    )
    for idx, (offset, pan) in enumerate(confetti):
        mix_into(buf, pop(520.0 + idx * 55, 1450.0 + idx * 80, 0.08, vol=0.28, pan=pan), offset)
        burst = noise_burst(0.08, seed=1150 + idx, highpass=True, lowpass_window=2, vol=0.35, pan=pan)
        t_b = np.arange(len(burst), dtype=np.float64) / SR
        burst *= np.exp(-t_b / 0.016)[:, None]
        mix_into(buf, burst, offset)
        mix_into(buf, bell(2093.0 + (idx % 4) * 260.0, 0.55, vol=0.22, pan=pan), offset + 0.02)

    return add_arena_reverb(buf, wet=0.28)


def _sighing_voice(f_start: float, f_end: float, dur: float, vol: float = 0.45, pan: float = 0.0) -> np.ndarray:
    """Warm, emotional cello/horn-like tone with vibrato and optional downward sigh."""
    n = max(1, int(round(dur * SR)))
    t = np.arange(n, dtype=np.float64) / SR
    u = t / max(1e-4, dur)
    glide = f_start + (f_end - f_start) * (u ** 1.6)
    vibrato = 1.0 + 0.007 * np.sin(2.0 * math.pi * 5.2 * t) * np.clip((t - 0.10) / 0.25, 0.0, 1.0)
    phase = 2.0 * math.pi * np.cumsum(glide * vibrato) / SR
    sig = (
        0.72 * np.sin(phase)
        + 0.32 * np.sin(phase * 2.0) * np.exp(-t / 0.55)
        + 0.14 * np.sin(phase * 3.0) * np.exp(-t / 0.30)
    )
    env = np.ones(n, dtype=np.float64)
    atk_n = min(n, int(0.035 * SR))
    if atk_n > 1:
        env[:atk_n] = np.linspace(0.0, 1.0, atk_n)
    rel_n = min(n, int(max(0.08, dur * 0.42) * SR))
    if rel_n > 1:
        env[-rel_n:] *= np.linspace(1.0, 0.0, rel_n) ** 1.3
    return _to_stereo(sig * env * vol, pan=pan)


def sfx_12_match_lose_outro() -> np.ndarray:
    """EMOTIONAL / REGRETFUL DEFEAT OUTRO: hollow thud + sighing descending minor melody."""
    buf = make_buffer(2.30)
    mix_into(buf, heavy_impact(0.40, f_start=170.0, f_end=32.0, drive=3.5, vol=0.72), 0.0)
    mix_into(buf, fm_metallic(196.0, 1.414, 4.2, 0.85, vol=0.28, pan=0.0), 0.0)

    # Sustained dark C minor pad underneath (C3 + G3 + Eb4)
    for freq, pan, v in ((130.81, -0.35, 0.34), (196.00, 0.35, 0.30), (311.13, 0.0, 0.24)):
        mix_into(buf, supersaw_brass(freq, 2.05, vol=v, pan=pan, detune=0.006, bright=0.65), 0.12)

    # Regretful descending melody: G4 -> F4 -> Eb4 -> D4 -> sighing droop C4 -> B3 -> C4
    melody = (
        (392.00, 392.00, 0.14, 0.34, 0.46),
        (349.23, 349.23, 0.46, 0.34, 0.46),
        (311.13, 311.13, 0.78, 0.34, 0.48),
        (293.66, 293.66, 1.10, 0.36, 0.46),
        (261.63, 246.94, 1.42, 0.84, 0.56),  # mournful droop on final note
    )
    for f0, f1, offset, dur, v in melody:
        mix_into(buf, _sighing_voice(f0, f1, dur, vol=v, pan=0.0), offset)

    # Lonely echoing high bells (G5 -> Eb5 -> C5)
    for freq, offset, pan in ((783.99, 0.16, -0.38), (622.25, 0.80, 0.38), (523.25, 1.44, 0.0)):
        mix_into(buf, bell(freq, 0.72, vol=0.22, pan=pan), offset)

    return add_arena_reverb(buf, wet=0.36)


GENERATORS = (
    ("01_windup.wav", sfx_01_windup, 1.45, 0.96),
    ("02_impact_win.wav", sfx_02_impact_win, 1.45, 0.96),
    ("03_impact_lose.wav", sfx_03_impact_lose, 1.45, 0.96),
    ("04_coin_1.wav", sfx_04_coin_1, 2.50, 0.98),
    ("05_coin_2_double.wav", sfx_05_coin_2_double, 2.70, 0.98),
    ("06_combo_streak.wav", sfx_06_combo_streak, 1.45, 0.96),
    ("07_round_card.wav", sfx_07_round_card, 1.45, 0.96),
    ("08_ready.wav", sfx_08_ready, 3.00, 0.98),
    ("09_set.wav", sfx_09_set, 3.00, 0.98),
    ("10_go.wav", sfx_10_go, 3.00, 0.98),
    ("11_match_win_fanfare.wav", sfx_11_match_win_fanfare, 1.45, 0.96),
    ("12_match_lose_outro.wav", sfx_12_match_lose_outro, 1.80, 0.96),
)


def main() -> None:
    SFX_DIR.mkdir(parents=True, exist_ok=True)
    for filename, fn, drive, peak_target in GENERATORS:
        out_path = SFX_DIR / filename
        dur, peak, rms = write_wav(out_path, fn(), drive=drive, peak_target=peak_target)
        size_kb = out_path.stat().st_size / 1024.0
        print(
            f"Generated {filename:26s} | {dur:4.2f}s | peak={peak:.2f} | "
            f"rms={rms:.3f} | {size_kb:6.1f} KB"
        )


if __name__ == "__main__":
    main()
