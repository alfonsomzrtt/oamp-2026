"""Arcade "Block Clash" animation engine and polyphonic SFX player.

All drawing lives in ``ArcadeClashFX``, rendering onto a plain ``tk.Canvas``
from a ``ClashState`` snapshot. ``ArcadeAudioPlayer`` preloads the WAV pack
in ``sfx/`` and mixes overlapping cues on a non-blocking audio stream.
"""

from __future__ import annotations

import math
import random
import threading
import time
import tkinter as tk
import wave
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Callable

import numpy as np

from ui.theme import FONT


# ── Arcade palette (intentionally vivid and theme independent) ─────────────
FX_BG = "#070B12"
FX_BG_LIFT = "#111B2B"
FX_PANEL = "#132033"
FX_PANEL_DIM = "#0A111B"
FX_LINE = "#24354F"
FX_TEXT = "#F4F7FB"
FX_MUTED = "#7F8CA3"
P1_COLOR = "#FFFFFF"
P1_DEEP = "#0E3F6E"
P2_COLOR = "#FF4F5E"
P2_DEEP = "#6E1621"
GOLD = "#FFC93C"
GOLD_DEEP = "#A86A12"
WHITE = "#FFFFFF"
INK = "#04060A"
MISS_RED = "#FF2E43"
CONFETTI_COLORS = (GOLD, P1_COLOR, P2_COLOR, "#4CD38A", WHITE)
TEAM = {1: (P1_COLOR, P1_DEEP), 2: (P2_COLOR, P2_DEEP)}

ARCADE_FONT = "Impact"      # bawaan Windows; Tk otomatis fallback bila tidak ada
UI_FONT = FONT.P
DEFAULT_SFX_DIR = Path(__file__).resolve().parent.parent / "sfx"


# ── Math / color helpers ───────────────────────────────────────────────────

def clamp01(value: float) -> float:
    return 0.0 if value < 0 else 1.0 if value > 1 else value


def seg(t: float, start: float, end: float) -> float:
    """Normalised progress of ``t`` inside [start, end]."""
    return clamp01((t - start) / (end - start))


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def ease_out(t: float) -> float:
    return 1 - (1 - t) ** 3


def ease_in(t: float) -> float:
    return t ** 3


def ease_in_out(t: float) -> float:
    return 4 * t ** 3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def ease_out_back(t: float, overshoot: float = 2.2) -> float:
    t -= 1
    return 1 + (overshoot + 1) * t ** 3 + overshoot * t ** 2


@lru_cache(maxsize=8192)
def _mix_step(c1: str, c2: str, step: int) -> str:
    t = step / 64
    a = (int(c1[1:3], 16), int(c1[3:5], 16), int(c1[5:7], 16))
    b = (int(c2[1:3], 16), int(c2[3:5], 16), int(c2[5:7], 16))
    return "#%02x%02x%02x" % tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def mix(c1: str, c2: str, t: float) -> str:
    """Blend two hex colors. Tk has no alpha, so fades are done by mixing."""
    return _mix_step(c1, c2, round(clamp01(t) * 64))


# Rules: Rounds 1-8 are worth 1 point each (total 8). If not tied after
# round 8 (5-3, 6-2, 7-1, 8-0), the match ends with margin >= 2. If tied 4-4,
# a single round 9 tie-break (Golden Pattern) worth 2 points decides the match
# (6-4 or 4-6), guaranteeing margin >= 2 with zero infinite deuce loops.
def round_point_value(round_num: int, total_rounds: int = 8) -> int:
    return 2 if round_num >= 9 else 1


def match_point_players(
    scores: dict[int, int],
    next_round: int,
    total_rounds: int = 8,
) -> tuple[int, ...]:
    """Players who clinch the match by winning ``next_round``."""
    if next_round == 9:
        return (1, 2) if scores[1] == scores[2] else ()
    if next_round < 1 or next_round > 8:
        return ()
    if max(scores[1], scores[2]) >= 5:
        return ()  # already decided
    return tuple(player for player in (1, 2) if scores[player] + 1 >= 5)


# ── Rally description ──────────────────────────────────────────────────────

@dataclass
class ClashState:
    winner: int                         # 1 / 2, or 0 for an idle scene
    point_value: int = 1
    scores_before: dict[int, int] = field(default_factory=lambda: {1: 0, 2: 0})
    scores_after: dict[int, int] | None = None
    local_player: int = 0               # 0 = netral / penonton
    round_num: int = 1
    total_rounds: int = 8
    history: list[int] = field(default_factory=list)  # pemenang rally sebelumnya
    player_names: dict[int, str] | None = None
    match_finished: bool | None = None

    def __post_init__(self) -> None:
        if self.scores_after is None:
            self.scores_after = dict(self.scores_before)
            if self.winner in (1, 2):
                self.scores_after[self.winner] += self.point_value

    def role_tag(self, player: int) -> str:
        if player == self.local_player:
            return "KAMU"
        if self.local_player:
            return "LAWAN"
        return f"PEMAIN {player}"

    def display_name(self, player: int) -> str:
        if self.player_names:
            custom = str(self.player_names.get(player, "")).strip()
            if custom:
                return custom
        return self.role_tag(player)

    @property
    def match_over(self) -> bool:
        if self.match_finished is not None:
            return bool(self.match_finished)
        if self.winner not in (1, 2):
            return False
        if self.round_num >= 9:
            return True
        if self.round_num == 8:
            return self.scores_after[1] != self.scores_after[2]
        return False

    @property
    def is_final_round(self) -> bool:
        """True when this rally is the round-9 2-point tie-break."""
        return self.round_num >= 9

    @property
    def streak(self) -> int:
        if self.winner not in (1, 2):
            return 0
        count = 1
        for previous in reversed(self.history):
            if previous != self.winner:
                break
            count += 1
        return count

    @property
    def final_winner(self) -> int:
        p1, p2 = self.scores_after[1], self.scores_after[2]
        return 1 if p1 > p2 else 2


# ── Polyphonic SFX player ──────────────────────────────────────────────────

_STATIC_EVENT_CLIPS = {
    "windup": "01_windup.wav",
    "token_1": "04_coin_1.wav",
    "token_2": "05_coin_2_double.wav",
    "combo": "06_combo_streak.wav",
    "round_card": "07_round_card.wav",
    "ready": "08_ready.wav",
    "set": "09_set.wav",
    "go": "10_go.wav",
}


class ArcadeAudioPlayer:
    """Non-blocking polyphonic WAV mixer backed by ``sounddevice.OutputStream``."""

    SAMPLE_RATE = 44100

    def __init__(self, sfx_dir: Path | str = DEFAULT_SFX_DIR) -> None:
        self.sfx_dir = Path(sfx_dir)
        self._clips: dict[str, np.ndarray] = {}
        self._voices: list[list[object]] = []
        self._lock = threading.Lock()
        self._stream = None
        self._muted = False
        self._preload()

    @staticmethod
    def resolve_clip_name(event_name: str, state: ClashState) -> str | None:
        if event_name == "impact":
            if state.local_player and state.winner != state.local_player:
                return "03_impact_lose.wav"
            return "02_impact_win.wav"
        if event_name == "game":
            if state.local_player and state.final_winner != state.local_player:
                return "12_match_lose_outro.wav"
            return "11_match_win_fanfare.wav"
        return _STATIC_EVENT_CLIPS.get(event_name)

    def _preload(self) -> None:
        if not self.sfx_dir.is_dir():
            return
        for path in sorted(self.sfx_dir.glob("*.wav")):
            try:
                data = self._load_wav(path)
            except Exception:
                continue
            if data is not None:
                self._clips[path.name] = data

    @classmethod
    def _load_wav(cls, path: Path) -> np.ndarray | None:
        with wave.open(str(path), "rb") as wf:
            channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            frames = wf.readframes(wf.getnframes())
        if sampwidth != 2 or not frames:
            return None
        pcm = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
        if channels == 1:
            stereo = np.column_stack((pcm, pcm))
        else:
            stereo = pcm.reshape(-1, channels)[:, :2]
        return np.ascontiguousarray(stereo, dtype=np.float32)

    def _ensure_stream(self) -> bool:
        if self._stream is not None:
            return True
        try:
            import sounddevice as sd

            self._stream = sd.OutputStream(
                samplerate=self.SAMPLE_RATE,
                channels=2,
                dtype="float32",
                blocksize=512,
                callback=self._audio_callback,
            )
            self._stream.start()
            return True
        except Exception:
            self._stream = None
            return False

    def _audio_callback(self, outdata, frames, _time_info, _status) -> None:
        outdata.fill(0.0)
        with self._lock:
            if not self._voices:
                return
            remaining: list[list[object]] = []
            for voice in self._voices:
                clip: np.ndarray = voice[0]  # type: ignore[assignment]
                cursor: int = voice[1]       # type: ignore[assignment]
                avail = len(clip) - cursor
                if avail <= 0:
                    continue
                take = min(frames, avail)
                outdata[:take] += clip[cursor:cursor + take]
                if cursor + take < len(clip):
                    voice[1] = cursor + take
                    remaining.append(voice)
            self._voices = remaining
        np.clip(outdata, -0.98, 0.98, out=outdata)

    def set_muted(self, muted: bool) -> None:
        self._muted = bool(muted)
        if self._muted:
            with self._lock:
                self._voices.clear()

    def play_clip(self, filename: str | None) -> bool:
        if self._muted or not filename:
            return False
        clip = self._clips.get(filename)
        if clip is None or not self._ensure_stream():
            return False
        with self._lock:
            self._voices.append([clip, 0])
        return True

    def play_event(self, event_name: str, state: ClashState) -> bool:
        return self.play_clip(self.resolve_clip_name(event_name, state))

    def close(self) -> None:
        with self._lock:
            self._voices.clear()
        stream = self._stream
        self._stream = None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass


# ── Animation engine ───────────────────────────────────────────────────────

class ArcadeClashFX:
    """Frame-based arcade point animation rendered on a plain ``tk.Canvas``."""

    T_IMPACT = 0.30
    HITSTOP = 0.09
    FLASH = 0.06
    T_TOKEN = 0.72
    TOKEN_FLIGHT = 0.52
    TOKEN_GAP = 0.20
    # UX pacing: hold the result ~1 s so it can be read, announce the next
    # pattern, then an even 0.8 s READY / SET / GO cadence so both players
    # can put their hands back on the blocks before the race restarts.
    T_NEXT = 2.60       # banner exits, "POLA n" card
    T_READY = 3.40
    T_SET = 4.20
    T_GO = 5.00
    END_ROUND = 5.60
    END_MATCH = 5.40
    FRAME_MS = 16

    def __init__(
        self,
        canvas: tk.Canvas,
        state: ClashState,
        on_event: Callable[[str], None] | None = None,
        seed: int | None = None,
        mode: str = "full",
    ) -> None:
        self.canvas = canvas
        self.state = state
        self.on_event = on_event
        self.mode = mode
        self._job: str | None = None
        self._t0 = 0.0
        self._speed = 1.0
        self._on_done: Callable[[], None] | None = None
        self._fired: set[str] = set()
        self._bg = FX_BG
        self.w = self.h = 0.0
        self.k = 1.0

        rng = random.Random(
            seed if seed is not None else state.round_num * 7919 + state.winner
        )
        self._particles = [
            (
                rng.uniform(0, math.tau),
                rng.uniform(0.55, 1.0),
                rng.uniform(2.5, 6.5),
                index,
            )
            for index in range(56)
        ]
        self._cracks = self._make_cracks(rng)
        self._confetti = [
            (
                rng.random(), rng.uniform(0, 0.7), rng.uniform(0.32, 0.62),
                rng.uniform(6, 22), rng.uniform(2, 5),
                rng.choice(CONFETTI_COLORS), rng.uniform(4, 9),
                rng.uniform(0, math.tau),
            )
            for _ in range(90)
        ]
        self._spike_seed = rng.randrange(1 << 30)

    # ── public API ────────────────────────────────────────────────────────
    @property
    def winner(self) -> int:
        return self.state.winner if self.state.winner in (1, 2) else 0

    @property
    def loser(self) -> int:
        return 3 - self.winner if self.winner else 0

    @property
    def token_count(self) -> int:
        return max(1, min(3, self.state.point_value))

    @property
    def duration(self) -> float:
        if self.mode == "point_only":
            return self.T_NEXT + self.HITSTOP
        end = self.END_MATCH if self.state.match_over else self.END_ROUND
        if self.mode == "countdown_only":
            return max(0.1, end - self.T_NEXT)
        return end + self.HITSTOP

    def play(
        self,
        on_done: Callable[[], None] | None = None,
        speed: float = 1.0,
    ) -> None:
        self.cancel()
        self._on_done = on_done
        self._speed = max(0.05, speed)
        self._fired.clear()
        self._t0 = time.perf_counter()
        self._tick()

    def cancel(self) -> None:
        if self._job is not None:
            try:
                self.canvas.after_cancel(self._job)
            except tk.TclError:
                pass
            self._job = None

    def hit_time(self, index: int) -> float:
        return self.T_TOKEN + self.TOKEN_FLIGHT + index * self.TOKEN_GAP

    # ── loop ──────────────────────────────────────────────────────────────
    def _tick(self) -> None:
        if not self.canvas.winfo_exists():
            return
        raw = (time.perf_counter() - self._t0) * self._speed
        self.render(min(raw, self.duration))
        self._fire_events(raw)
        if raw < self.duration:
            self._job = self.canvas.after(self.FRAME_MS, self._tick)
            return
        self._job = None
        if self._on_done:
            self._on_done()

    def _fire_events(self, raw: float) -> None:
        if not self.on_event or not self.winner:
            return
        if self.mode == "countdown_only":
            if self.state.match_over:
                events = [("game", 0.10)]
            else:
                events = [
                    ("round_card", 0.12),
                    ("ready", self.T_READY - self.T_NEXT),
                    ("set", self.T_SET - self.T_NEXT),
                    ("go", self.T_GO - self.T_NEXT),
                ]
        else:
            events: list[tuple[str, float]] = [
                ("windup", 0.0),
                ("impact", self.T_IMPACT),
            ]
            if self.state.streak >= 2:
                events.append(("combo", self.T_IMPACT + 0.30 + self.HITSTOP))
            events += [
                (f"token_{i + 1}", self.hit_time(i) + self.HITSTOP)
                for i in range(self.token_count)
            ]
            if self.mode != "point_only":
                if self.state.match_over:
                    events.append(("game", self.T_NEXT + 0.10 + self.HITSTOP))
                else:
                    events.append(("round_card", self.T_NEXT + 0.12 + self.HITSTOP))
                    events.append(("ready", self.T_READY + self.HITSTOP))
                    events.append(("set", self.T_SET + self.HITSTOP))
                    events.append(("go", self.T_GO + self.HITSTOP))
        for name, at in events:
            if raw >= at and name not in self._fired:
                self._fired.add(name)
                self.on_event(name)

    def _eff(self, raw: float) -> float:
        """Effective animation time with the impact hit-stop removed."""
        if raw < self.T_IMPACT:
            return raw
        if raw < self.T_IMPACT + self.HITSTOP:
            return self.T_IMPACT
        return raw - self.HITSTOP

    # ── frame ─────────────────────────────────────────────────────────────
    def render(self, raw: float) -> None:
        canvas = self.canvas
        canvas.delete("all")
        self.w = max(canvas.winfo_width(), 320)
        self.h = max(canvas.winfo_height(), 240)
        self.k = max(0.45, min(1.6, min(self.w / 980, self.h / 560)))
        self._layout()

        if not self.winner:
            self._draw_idle()
            return

        if self.mode == "countdown_only":
            e = self.T_NEXT + raw
            self._draw_background(e)
            self._draw_tug_bar(e)
            self._draw_panel(1, e)
            self._draw_panel(2, e)
            if self.state.match_over:
                self._draw_final(e)
            else:
                self._draw_next(e)
            self._apply_shake(raw, e)
            return

        e = self._eff(raw)
        if self.T_IMPACT <= raw < self.T_IMPACT + self.FLASH:
            self._draw_flash_frame()
        else:
            self._draw_background(e)
            self._draw_speed_lines(e)
            self._draw_slash(e)
            self._draw_tug_bar(e)
            self._draw_panel(1, e)
            self._draw_panel(2, e)
            self._draw_burst(e)
            self._draw_tokens(e)
            self._draw_banner(e)
            if self.mode != "point_only":
                if self.state.match_over:
                    self._draw_final(e)
                else:
                    self._draw_next(e)
        self._apply_shake(raw, e)

    def _layout(self) -> None:
        w, h, k = self.w, self.h, self.k
        self.cx = w / 2
        bar_top = h * 0.06
        self.bar = (w * 0.07, bar_top, w * 0.93, bar_top + max(10, 18 * k))
        self.pip_y = self.bar[3] + 16 * k
        self.band_y = h * 0.265
        self.band_h = max(46, h * 0.16)
        panel_w = w * 0.34
        top, bottom = h * 0.42, h * 0.89
        self.boxes = {
            1: (w * 0.05, top, w * 0.05 + panel_w, bottom),
            2: (w * 0.95 - panel_w, top, w * 0.95, bottom),
        }
        self.center_c = (w / 2, h * 0.65)

    def _score_y(self, player: int) -> float:
        _, y1, _, y2 = self.boxes[player]
        return (y1 + y2) / 2 + 10 * self.k

    def _scores_shown(self, e: float) -> dict[int, int]:
        state = self.state
        if not self.winner:
            return dict(state.scores_after)
        arrived = sum(1 for i in range(self.token_count) if e >= self.hit_time(i))
        if arrived >= self.token_count:
            return dict(state.scores_after)
        shown = dict(state.scores_before)
        shown[self.winner] += arrived
        return shown

    # ── drawing primitives ────────────────────────────────────────────────
    def _text(
        self, x: float, y: float, text: str, px: float, fill: str, *,
        font: str = ARCADE_FONT, weight: str | None = None,
        stroke: int | None = None, outline: str = INK,
        extrude: int = 0, extrude_color: str = INK,
        angle: float = 0.0, anchor: str = "center",
    ) -> None:
        canvas = self.canvas
        px = max(6, int(px))
        spec = (font, -px, weight) if weight else (font, -px)
        if stroke is None:
            stroke = max(1, round(px / 14))
        common = {"text": text, "font": spec, "angle": angle, "anchor": anchor}
        if extrude:
            depth = max(1.0, px / 26)
            for i in range(extrude, 0, -1):
                canvas.create_text(
                    x + i * depth, y + i * depth, fill=extrude_color, **common,
                )
        if stroke:
            for dx, dy in (
                (-1, -1), (1, -1), (-1, 1), (1, 1),
                (0, -1.4), (0, 1.4), (-1.4, 0), (1.4, 0),
            ):
                canvas.create_text(
                    x + dx * stroke, y + dy * stroke, fill=outline, **common,
                )
        canvas.create_text(x, y, fill=fill, **common)

    @staticmethod
    def _rotated_square(cx: float, cy: float, half: float, angle: float) -> list[float]:
        points = []
        for corner in range(4):
            a = angle + math.pi / 4 + corner * math.pi / 2
            points.extend((
                cx + math.cos(a) * half * math.sqrt(2),
                cy + math.sin(a) * half * math.sqrt(2),
            ))
        return points

    @staticmethod
    def _make_cracks(rng: random.Random) -> list[list[tuple[float, float]]]:
        cracks = []
        for branch in range(7):
            angle = branch * math.tau / 7 + rng.uniform(-0.3, 0.3)
            u, v = 0.5 + rng.uniform(-0.05, 0.05), 0.48
            line = [(u, v)]
            for _step in range(4):
                angle += rng.uniform(-0.45, 0.45)
                length = rng.uniform(0.09, 0.16)
                u = min(0.98, max(0.02, u + math.cos(angle) * length))
                v = min(0.98, max(0.08, v + math.sin(angle) * length * 0.8))
                line.append((u, v))
            cracks.append(line)
        return cracks

    # ── scene layers ──────────────────────────────────────────────────────
    def _draw_dots(self, color: str) -> None:
        step = max(30.0, 56 * self.k)
        y = step / 2
        while y < self.h:
            x = step / 2
            while x < self.w:
                self.canvas.create_rectangle(
                    x, y, x + 2, y + 2, fill=color, outline="",
                )
                x += step
            y += step

    def _draw_idle(self) -> None:
        self._bg = FX_BG_LIFT
        self.canvas.create_rectangle(
            -80, -80, self.w + 80, self.h + 80, fill=self._bg, outline="",
        )
        self._draw_dots(mix(FX_LINE, self._bg, 0.3))
        self._draw_tug_bar(0.0, idle=True)
        self._draw_panel(1, 0.0, idle=True)
        self._draw_panel(2, 0.0, idle=True)

        # Clean VS emblem between the White P1 and Red P2 panels
        cx, cy = self.center_c
        r = 34 * self.k
        self.canvas.create_polygon(
            cx, cy - r, cx + r, cy, cx, cy + r, cx - r, cy,
            fill=FX_PANEL, outline=GOLD, width=max(2, round(3 * self.k)),
        )
        self._text(cx, cy, "VS", 28 * self.k, GOLD, extrude=2, stroke=2)

        state = self.state
        if state.round_num <= 9 and not state.match_over:
            value = round_point_value(state.round_num, state.total_rounds)
            title = "TIE-BREAK" if state.round_num == 9 else f"POLA {state.round_num}"
            self._text(
                self.cx, self.band_y, title,
                44 * self.k, GOLD if value == 2 else FX_TEXT,
                extrude=3, extrude_color=FX_LINE,
            )
            self._text(
                self.cx, self.band_y + self.band_h * 0.42,
                "TIE-BREAK • NILAI 2 POIN" if value == 2
                else "SATU POLA • PEREBUTAN 1 POIN",
                13 * self.k, GOLD if value == 2 else FX_MUTED,
                font=UI_FONT, weight="bold", stroke=0,
            )

    def _draw_background(self, e: float) -> None:
        windup = seg(e, 0.0, self.T_IMPACT)
        after = (
            1 - seg(e, self.T_IMPACT, self.T_IMPACT + 0.8)
            if e >= self.T_IMPACT else 0.0
        )
        _, deep = TEAM[self.winner]
        base = mix(FX_BG_LIFT, FX_BG, windup)
        self._bg = mix(base, deep, 0.45 * after)
        self.canvas.create_rectangle(
            -80, -80, self.w + 80, self.h + 80, fill=self._bg, outline="",
        )
        self._draw_dots(mix(FX_LINE, self._bg, 0.3 + 0.5 * windup))

    def _draw_speed_lines(self, e: float) -> None:
        if e < self.T_IMPACT:
            intensity = ease_in(seg(e, 0.04, self.T_IMPACT))
        else:
            intensity = 1 - ease_out(seg(e, self.T_IMPACT, self.T_IMPACT + 0.7))
        if intensity < 0.03:
            return
        team, _ = TEAM[self.winner]
        cx, cy = self.center_c
        reach = max(
            math.hypot(cx, cy), math.hypot(self.w - cx, cy),
            math.hypot(cx, self.h - cy), math.hypot(self.w - cx, self.h - cy),
        ) * 1.1
        rng = random.Random(int(e * 45) + self._spike_seed)
        count = 46
        for i in range(count):
            angle = math.tau * i / count + rng.uniform(-0.06, 0.06)
            inner = reach * (0.92 - 0.5 * intensity + rng.uniform(-0.06, 0.08))
            spread = rng.uniform(0.008, 0.022) * (0.6 + intensity)
            base_color = WHITE if i % 3 == 0 else team
            self.canvas.create_polygon(
                cx + math.cos(angle - spread) * reach,
                cy + math.sin(angle - spread) * reach,
                cx + math.cos(angle + spread) * reach,
                cy + math.sin(angle + spread) * reach,
                cx + math.cos(angle) * inner,
                cy + math.sin(angle) * inner,
                fill=mix(base_color, self._bg, 1 - 0.8 * intensity),
                outline="",
            )

    def _draw_slash(self, e: float) -> None:
        t0 = self.T_IMPACT
        if not t0 <= e <= t0 + 0.4:
            return
        reveal = ease_out(seg(e, t0, t0 + 0.12))
        fade = seg(e, t0 + 0.08, t0 + 0.4)
        team, _ = TEAM[self.winner]
        cx, cy = self.center_c
        direction = -1 if self.winner == 1 else 1
        length = max(self.w, self.h) * 0.75
        angle = 0.38
        sx = cx - direction * length * math.cos(angle)
        sy = cy + length * math.sin(angle)
        ex = cx + direction * length * math.cos(angle)
        ey = cy - length * math.sin(angle)
        tx, ty = lerp(sx, ex, reveal), lerp(sy, ey, reveal)
        thick = (34 * (1 - fade) + 3) * self.k
        self.canvas.create_line(
            sx, sy, tx, ty, fill=mix(team, self._bg, fade),
            width=thick, capstyle=tk.ROUND,
        )
        self.canvas.create_line(
            sx, sy, tx, ty, fill=mix(WHITE, self._bg, fade),
            width=max(1, thick * 0.32), capstyle=tk.ROUND,
        )

    def _draw_tug_bar(self, e: float, idle: bool = False) -> None:
        canvas, k, state = self.canvas, self.k, self.state
        x1, y1, x2, y2 = self.bar

        def ratio(scores: dict[int, int]) -> float:
            total = scores[1] + scores[2]
            return 0.5 if total <= 0 else scores[1] / total

        shown = self._scores_shown(e)
        front = ratio(shown)
        if idle:
            ghost = front
        else:
            last_hit = self.hit_time(self.token_count - 1)
            ghost = lerp(
                ratio(state.scores_before), front,
                ease_out(seg(e, last_hit + 0.2, last_hit + 0.75)),
            )
        split = x1 + (x2 - x1) * front
        ghost_split = x1 + (x2 - x1) * ghost

        canvas.create_rectangle(
            x1 - 3 * k, y1 - 3 * k, x2 + 3 * k, y2 + 3 * k,
            fill=INK, outline=FX_LINE, width=2,
        )
        canvas.create_rectangle(x1, y1, split, y2, fill=P1_COLOR, outline="")
        canvas.create_rectangle(split, y1, x2, y2, fill=P2_COLOR, outline="")
        sheen = (y2 - y1) * 0.35
        canvas.create_rectangle(
            x1, y1, split, y1 + sheen,
            fill=mix(P1_COLOR, WHITE, 0.35), outline="",
        )
        canvas.create_rectangle(
            split, y1, x2, y1 + sheen,
            fill=mix(P2_COLOR, WHITE, 0.35), outline="",
        )
        if abs(ghost_split - split) > 1:
            blink = 0.5 + 0.5 * math.sin(e * 40)
            canvas.create_rectangle(
                min(split, ghost_split), y1,
                max(split, ghost_split), y2,
                fill=mix(WHITE, GOLD, 0.4 * blink), outline="",
            )
        mid_y = (y1 + y2) / 2
        r = (y2 - y1) * 0.95
        canvas.create_polygon(
            split, mid_y - r, split + r * 0.6, mid_y,
            split, mid_y + r, split - r * 0.6, mid_y,
            fill=GOLD, outline=INK, width=2,
        )

        label_y = y2 + 17 * k
        for player, x, anchor in ((1, x1, "w"), (2, x2, "e")):
            team, _ = TEAM[player]
            tag = state.display_name(player).upper()
            text = (
                f"P{player} {tag}   {shown[player]}" if player == 1
                else f"{shown[player]}   {tag} P{player}"
            )
            self._text(x, label_y, text, 20 * k, team, anchor=anchor, stroke=1)

        # rally pips
        total = max(state.total_rounds, 9 if (state.round_num >= 9 or (state.round_num == 8 and not idle and not state.match_over)) else 8)
        gap = 20 * k
        start_x = self.cx - gap * (total - 1) / 2
        for r_index in range(1, total + 1):
            px = start_x + (r_index - 1) * gap
            size = (7 if r_index == 9 else 5) * k
            owner = (
                state.history[r_index - 1]
                if r_index - 1 < len(state.history) else 0
            )
            if (not idle and r_index == state.round_num
                    and e >= self.hit_time(0)):
                owner = self.winner
            if owner:
                fill, outline = TEAM[owner][0], INK
            else:
                fill, outline = FX_PANEL_DIM, FX_LINE
                if r_index == state.round_num:
                    outline = mix(GOLD, FX_LINE, 0.5 + 0.5 * math.sin(e * 10))
            canvas.create_polygon(
                px, self.pip_y - size, px + size, self.pip_y,
                px, self.pip_y + size, px - size, self.pip_y,
                fill=fill, outline=outline, width=2,
            )
        round_value = round_point_value(min(state.round_num, total), total)
        rally_label = (
            "TIE-BREAK  •  NILAI x2" if state.round_num >= 9
            else f"RALLY {min(state.round_num, 8)}/8"
            + ("  •  PENENTU" if state.round_num == 8 else "")
        )
        self._text(
            self.cx, self.pip_y + 17 * k,
            rally_label,
            11 * k, GOLD if (round_value == 2 or state.round_num == 8) else FX_MUTED,
            font=UI_FONT, weight="bold", stroke=0,
        )

    def _draw_panel(self, player: int, e: float, idle: bool = False) -> None:
        canvas, k, state = self.canvas, self.k, self.state
        x1, y1, x2, y2 = self.boxes[player]
        team, deep = TEAM[player]
        is_winner = not idle and player == self.winner
        is_loser = not idle and player == self.loser
        first_hit = self.hit_time(0)
        hits = [self.hit_time(i) for i in range(self.token_count)]
        dim = seg(e, first_hit, first_hit + 0.25) if is_loser else 0.0

        if not idle and e < self.T_IMPACT:
            windup = seg(e, 0.04, self.T_IMPACT)
            jx = math.sin(e * 90 + player) * 2.5 * k * windup
            x1 += jx
            x2 += jx

        if is_loser and e >= first_hit:
            age = e - first_hit
            offset = math.sin(age * 75) * 16 * k * math.exp(-age * 6)
            x1 += offset
            x2 += offset
        pcx = (x1 + x2) / 2

        if is_winner and e >= self.T_IMPACT:
            glow = 0.5 + 0.5 * math.sin(e * 16)
            for ring in (3, 2, 1):
                pad = ring * 6 * k * (0.8 + 0.4 * glow)
                canvas.create_rectangle(
                    x1 - pad, y1 - pad, x2 + pad, y2 + pad,
                    outline=mix(team, self._bg, 0.25 + ring * 0.2),
                    width=max(1, round(3 * k)),
                )

        fill = mix(FX_PANEL, FX_PANEL_DIM, dim)
        outline = (
            team if (is_winner or not is_loser)
            else mix(team, FX_LINE, 0.72 * dim)
        )
        outline_width = max(2, round((4 if is_winner else 3) * k))
        canvas.create_rectangle(
            x1, y1, x2, y2, fill=fill, outline=outline, width=outline_width,
        )
        strip = 18 * k
        canvas.create_polygon(
            x1, y1, x2, y1, x2 - strip, y1 + strip, x1, y1 + strip,
            fill=mix(team, FX_LINE, dim), outline="",
        )
        self._text(
            x1 + 10 * k, y1 + strip / 2, f"P{player}", 13 * k, INK,
            anchor="w", stroke=0,
        )
        if state.player_names and state.player_names.get(player):
            self._text(
                x2 - 18 * k, y1 + strip / 2, state.role_tag(player),
                10 * k, INK, font=UI_FONT, weight="bold", anchor="e", stroke=0,
            )

        name = state.display_name(player).upper()
        self._text(
            pcx, y1 + strip + 24 * k, name, 24 * k,
            mix(team, FX_MUTED, dim), stroke=1,
        )

        score_y = self._score_y(player)
        shown = self._scores_shown(e)[player]
        pop = 0.0
        if is_winner:
            pop = min(
                1.0,
                sum(math.exp(-(e - hit) * 10) for hit in hits if e >= hit),
            )
        score_fill = WHITE if pop > 0.1 else mix(FX_TEXT, FX_MUTED, dim)
        self._text(
            pcx, score_y, str(shown), 68 * k * (1 + 0.5 * pop),
            score_fill, extrude=4 if is_winner else 2,
            extrude_color=deep if not is_loser else INK,
        )
        self._text(
            pcx, score_y + 48 * k, "POIN", 11 * k, FX_MUTED,
            font=UI_FONT, weight="bold", stroke=0,
        )

        if is_winner:
            for hit in hits:
                age = e - hit
                if 0 <= age < 0.8:
                    self._text(
                        pcx + (x2 - x1) * 0.28, score_y - 22 * k - age * 70 * k,
                        "+1", 30 * k, mix(GOLD, fill, seg(age, 0.45, 0.8)),
                        stroke=2 if age < 0.45 else 0,
                    )
            if e >= self.T_IMPACT + 0.15:
                self._text(pcx, y2 - 24 * k, "TERCEPAT!", 20 * k, GOLD, stroke=1)

        if is_loser and e >= first_hit:
            reveal = seg(e, first_hit, first_hit + 0.14)
            crack_color = mix(WHITE, fill, 0.45)
            for line in self._cracks:
                visible = 1 + int(reveal * (len(line) - 1))
                if visible < 2:
                    continue
                coords = []
                for u, v in line[:visible]:
                    coords.extend((x1 + u * (x2 - x1), y1 + v * (y2 - y1)))
                canvas.create_line(
                    *coords, fill=crack_color, width=max(1, round(2 * k)),
                )
            stamp = seg(e, first_hit + 0.02, first_hit + 0.22)
            if stamp > 0:
                scale = ease_out_back(stamp)
                self._text(
                    pcx, y2 - 28 * k, "TERLAMBAT!",
                    30 * k * (2.4 - 1.4 * scale), MISS_RED,
                    angle=10, stroke=2,
                )

        if idle:
            self._text(
                pcx, y2 - 24 * k, "SIAP BEREBUT", 12 * k, FX_MUTED,
                font=UI_FONT, weight="bold", stroke=0,
            )

        if (state.match_over and state.final_winner == player
                and e >= self.T_NEXT + 0.45):
            drop = ease_out_back(seg(e, self.T_NEXT + 0.45, self.T_NEXT + 0.75))
            base_y = y1 - 14 * k - (1 - drop) * 60 * k
            scale = 30 * k
            shape = (
                (-1, 0), (-1, -0.85), (-0.5, -0.35), (0, -1.1),
                (0.5, -0.35), (1, -0.85), (1, 0),
            )
            coords = []
            for sx, sy in shape:
                coords.extend((pcx + sx * scale, base_y + sy * scale))
            canvas.create_polygon(
                *coords, fill=GOLD, outline=INK, width=max(2, round(2 * k)),
            )

    def _draw_burst(self, e: float) -> None:
        age = (e - self.T_IMPACT) / 0.6
        if not 0 <= age <= 1:
            return
        canvas, k = self.canvas, self.k
        team, _ = TEAM[self.winner]
        cx, cy = self.center_c
        for color, delay, max_radius, max_width in (
            (WHITE, 0.0, 260, 10), (GOLD, 0.08, 330, 6), (team, 0.18, 400, 5),
        ):
            ring = clamp01((age - delay) / (1 - delay))
            if ring <= 0:
                continue
            radius = (20 + ease_out(ring) * max_radius) * k
            canvas.create_oval(
                cx - radius, cy - radius * 0.62,
                cx + radius, cy + radius * 0.62,
                outline=mix(color, self._bg, ring),
                width=max(1, round(max_width * k * (1 - ring))),
            )

        palette = (team, GOLD, WHITE, P1_COLOR, P2_COLOR)
        fade = seg(age, 0.55, 1.0)
        for angle, speed, size, index in self._particles:
            reach = 360 * k * speed
            dist = ease_out(age) * reach
            tail = ease_out(max(0.0, age - 0.08)) * reach
            gravity = age * age * 90 * k
            cos_a, sin_a = math.cos(angle), math.sin(angle)
            x, y = cx + cos_a * dist, cy + sin_a * dist * 0.8 + gravity
            tx = cx + cos_a * tail
            ty = cy + sin_a * tail * 0.8 + gravity * 0.85
            color = mix(palette[index % len(palette)], self._bg, fade)
            canvas.create_line(
                tx, ty, x, y, fill=color, width=max(1, round(size * 0.5 * k)),
            )
            if index % 2 == 0:
                canvas.create_polygon(
                    *self._rotated_square(
                        x, y, size * k * (1 - age * 0.5), angle + age * 6,
                    ),
                    fill=color, outline="",
                )

    def _draw_coin(
        self, x: float, y: float, radius: float, e: float, index: int,
    ) -> None:
        if radius < 1:
            return
        canvas, k = self.canvas, self.k
        spin = e * 14 + index * 1.3
        rx = max(2 * k, radius * abs(math.cos(spin)))
        rim = 2 * k
        canvas.create_oval(
            x - rx - rim, y - radius - rim, x + rx + rim, y + radius + rim,
            fill=INK, outline="",
        )
        canvas.create_oval(
            x - rx, y - radius, x + rx, y + radius,
            fill=GOLD, outline=GOLD_DEEP, width=max(1, round(2 * k)),
        )
        if rx > radius * 0.35:
            canvas.create_oval(
                x - rx * 0.62, y - radius * 0.62,
                x + rx * 0.62, y + radius * 0.62,
                fill=mix(GOLD, WHITE, 0.35), outline="",
            )
        if rx > radius * 0.55:
            canvas.create_text(
                x, y, text="+1", fill=INK,
                font=(ARCADE_FONT, -max(6, int(radius * 0.95))),
            )

    def _draw_tokens(self, e: float) -> None:
        canvas, k = self.canvas, self.k
        count = self.token_count
        cx, cy = self.center_c
        x1, _, x2, _ = self.boxes[self.winner]
        end = ((x1 + x2) / 2, self._score_y(self.winner))
        radius = 18 * k
        for i in range(count):
            spawn = self.T_IMPACT + 0.12 + i * 0.08
            start = self.T_TOKEN + i * self.TOKEN_GAP
            hit = start + self.TOKEN_FLIGHT
            if e < spawn:
                continue
            origin = (cx + (i - (count - 1) / 2) * 40 * k, cy)
            if e < start:
                grow = ease_out_back(seg(e, spawn, spawn + 0.2))
                hover = math.sin(e * 12 + i) * 6 * k
                self._draw_coin(origin[0], origin[1] + hover, radius * grow, e, i)
                continue
            control = (
                (origin[0] + end[0]) / 2,
                min(origin[1], end[1]) - self.h * 0.30,
            )

            def bezier(t: float) -> tuple[float, float]:
                inv = 1 - t
                return (
                    inv * inv * origin[0] + 2 * inv * t * control[0] + t * t * end[0],
                    inv * inv * origin[1] + 2 * inv * t * control[1] + t * t * end[1],
                )

            if e < hit:
                progress = (e - start) / self.TOKEN_FLIGHT
                for j in range(10, 0, -1):
                    tx, ty = bezier(ease_in_out(max(0.0, progress - j * 0.022)))
                    tr = radius * (1 - j * 0.075)
                    canvas.create_oval(
                        tx - tr, ty - tr, tx + tr, ty + tr,
                        fill=mix(GOLD, self._bg, 0.25 + j * 0.07), outline="",
                    )
                x, y = bezier(ease_in_out(progress))
                self._draw_coin(
                    x, y, radius * (1 + 0.25 * math.sin(progress * math.pi)), e, i,
                )
                continue

            age = e - hit
            if age < 0.35:
                p = age / 0.35
                ring = (10 + ease_out(p) * 55) * k
                canvas.create_oval(
                    end[0] - ring, end[1] - ring, end[0] + ring, end[1] + ring,
                    outline=mix(GOLD, self._bg, p), width=max(1, round(3 * k)),
                )
                for ray in range(10):
                    a = ray * math.tau / 10 + i
                    r1 = ring * 0.6
                    r2 = ring * (1.1 + 0.3 * (ray % 2))
                    canvas.create_line(
                        end[0] + math.cos(a) * r1, end[1] + math.sin(a) * r1,
                        end[0] + math.cos(a) * r2, end[1] + math.sin(a) * r2,
                        fill=mix(WHITE, self._bg, p), width=max(1, round(2 * k)),
                    )

    def _draw_banner(self, e: float) -> None:
        t0 = self.T_IMPACT
        if e < t0:
            return
        exit_progress = ease_in(seg(e, self.T_NEXT, self.T_NEXT + 0.22))
        if exit_progress >= 1:
            return
        canvas, k, state = self.canvas, self.k, self.state
        team, deep = TEAM[self.winner]
        w, by = self.w, self.band_y
        direction = -1 if self.winner == 1 else 1
        slide_in = 1 - ease_out(seg(e, t0, t0 + 0.14))
        offset = direction * w * slide_in - direction * w * 1.2 * exit_progress
        band_h = self.band_h * (0.3 + 0.7 * ease_out(seg(e, t0, t0 + 0.12)))
        top, bottom = by - band_h / 2, by + band_h / 2
        skew = band_h * 0.5

        canvas.create_polygon(
            offset - 60, top, offset + w + 60 + skew, top,
            offset + w + 60, bottom, offset - 60 - skew, bottom,
            fill=deep, outline="",
        )
        step = max(24.0, 48 * k)
        shift = (e * 520 * k) % step
        x = -band_h - step
        while x < w + band_h + step:
            xx = x + offset + shift * -direction
            canvas.create_line(
                xx, top, xx - skew, bottom,
                fill=mix(deep, team, 0.35), width=max(2, round(6 * k)),
            )
            x += step
        canvas.create_line(
            offset - 80, top, offset + w + 80, top,
            fill=team, width=max(2, round(4 * k)),
        )
        canvas.create_line(
            offset - 80, bottom, offset + w + 80, bottom,
            fill=team, width=max(2, round(4 * k)),
        )
        canvas.create_line(
            offset - 80, top + 7 * k, offset + w + 80, top + 7 * k,
            fill=GOLD, width=1,
        )

        appear = seg(e, t0 + 0.02, t0 + 0.24)
        if appear > 0:
            scale = ease_out_back(appear)
            title = (
                "DOUBLE STRIKE!" if state.point_value >= 2
                else f"P{self.winner} STRIKE!"
            )
            self._text(
                self.cx + offset, by, title, 74 * k * (2.7 - 1.7 * scale),
                mix(GOLD, WHITE, seg(e, t0 + 0.2, t0 + 0.45)),
                extrude=5, extrude_color=team, stroke=3, angle=3,
            )

        typing = seg(e, t0 + 0.22, t0 + 0.42)
        if typing > 0:
            value = state.point_value
            if state.local_player == self.winner:
                subtitle = f"KAMU MEREBUT {value} POIN!"
            elif state.local_player:
                subtitle = f"LAWAN MEREBUT {value} POIN"
            else:
                subtitle = f"PEMAIN {self.winner} MEREBUT {value} POIN!"
            subtitle = subtitle[:max(1, int(len(subtitle) * typing))]
            self._text(
                self.cx + offset, bottom + 18 * k, subtitle, 16 * k,
                GOLD, font=UI_FONT, weight="bold", stroke=1,
            )

        pop = seg(e, t0 + 0.3, t0 + 0.45)
        if pop > 0:
            scale = ease_out_back(pop)
            if state.streak >= 2:
                self._text(
                    self.cx + offset + w * 0.33, top - 4 * k,
                    f"COMBO x{state.streak}", 24 * k * scale, GOLD,
                    angle=8, stroke=2,
                )
            if state.point_value >= 2:
                self._text(
                    self.cx + offset - w * 0.33, top - 4 * k,
                    f"x{state.point_value} POIN", 26 * k * scale, GOLD,
                    angle=-8, stroke=2,
                )

    def _draw_next(self, e: float) -> None:
        t = self.T_NEXT
        if e < t + 0.12:
            return
        canvas, k, state = self.canvas, self.k, self.state
        by = self.band_y
        next_round = state.round_num + 1
        next_label = "TIE-BREAK" if next_round == 9 else f"POLA {next_round}"

        if e < self.T_READY:
            # Big round card: tells players what comes next before counting.
            card = ease_out_back(seg(e, t + 0.12, t + 0.32))
            leave = ease_in(seg(e, self.T_READY - 0.15, self.T_READY))
            self._text(
                self.cx - leave * self.w * 0.6, by,
                next_label, 70 * k * (1.6 - 0.6 * card),
                GOLD if next_round == 9 else FX_TEXT,
                extrude=5, extrude_color=GOLD_DEEP if next_round == 9 else FX_LINE,
                stroke=2,
            )
        else:
            label = seg(e, self.T_READY, self.T_READY + 0.2)
            sub = "TIE-BREAK  •  NILAI x2" if next_round == 9 else f"POLA {next_round} / 8"
            self._text(
                self.cx, by - self.band_h * 0.55,
                sub, 16 * k,
                mix(self._bg, GOLD if next_round == 9 else FX_MUTED, label),
                font=UI_FONT, weight="bold", stroke=0,
            )

        if self.T_READY <= e < self.T_GO:
            word, start = (
                ("READY", self.T_READY) if e < self.T_SET
                else ("SET", self.T_SET)
            )
            pop = seg(e, start, start + 0.2)
            scale = ease_out_back(pop)
            beat = e - start
            size = 64 * k * (1.8 - 0.8 * scale) * (1 + 0.04 * beat)
            # countdown pips: two beats before GO
            filled = 1 if word == "READY" else 2
            for i in range(3):
                px = self.cx + (i - 1) * 26 * k
                py = by + self.band_h * 0.48
                r = 7 * k
                lit = i < filled
                canvas.create_oval(
                    px - r, py - r, px + r, py + r,
                    fill=GOLD if lit else FX_PANEL_DIM,
                    outline=INK if lit else FX_LINE, width=2,
                )
            self._text(
                self.cx, by, word, size,
                FX_TEXT if word == "READY" else GOLD,
                extrude=4,
                extrude_color=FX_LINE if word == "READY" else GOLD_DEEP,
            )
        elif e >= self.T_GO:
            go = seg(e, self.T_GO, self.T_GO + 0.16)
            scale = ease_out_back(go, 2.6)
            ring_progress = seg(e, self.T_GO, self.T_GO + 0.4)
            if ring_progress < 1:
                radius = (40 + ease_out(ring_progress) * 300) * k
                canvas.create_oval(
                    self.cx - radius, by - radius * 0.45,
                    self.cx + radius, by + radius * 0.45,
                    outline=mix(GOLD, self._bg, ring_progress),
                    width=max(1, round(6 * k * (1 - ring_progress))),
                )
            size = 96 * k * (2.4 - 1.4 * scale) * (1 + 0.08 * (e - self.T_GO))
            self._text(
                self.cx, by, "GO!", size, GOLD, extrude=6,
                extrude_color=GOLD_DEEP, stroke=3,
            )

        tag = None
        if round_point_value(next_round, state.total_rounds) >= 2:
            tag = ("SERI 4-4!  •  TIE-BREAK NILAI x2", GOLD)
        else:
            players = match_point_players(
                state.scores_after, next_round, state.total_rounds,
            )
            if len(players) == 1:
                player = players[0]
                tag = (
                    "MATCH POINT — KAMU" if player == state.local_player
                    else f"MATCH POINT  P{player}",
                    TEAM[player][0],
                )
        if tag and e >= t + 0.45 and e < self.T_READY:
            blink = 0.5 + 0.5 * math.sin(e * 14)
            self._text(
                self.cx, by + self.band_h * 0.5 + 16 * k, tag[0],
                16 * k, mix(tag[1], self._bg, 0.5 * blink),
                font=UI_FONT, weight="bold", stroke=1,
            )

    def _draw_final(self, e: float) -> None:
        t = self.T_NEXT
        if e < t + 0.1:
            return
        canvas, k, state = self.canvas, self.k, self.state
        by = self.band_y

        for u, delay, speed, sway, freq, color, size, phase in self._confetti:
            age = e - (t + 0.15 + delay)
            if age < 0:
                continue
            y = -20 + age * speed * self.h
            if y > self.h + 20:
                continue
            x = u * self.w + math.sin(age * freq + phase) * sway * k
            flip = abs(math.cos(age * freq * 1.3 + phase))
            half = size * k / 2
            canvas.create_rectangle(
                x - half, y - half * flip, x + half, y + half * flip,
                fill=color, outline="",
            )

        slam = ease_out_back(seg(e, t + 0.1, t + 0.3), 2.4)
        self._text(
            self.cx, by, "GAME!", 110 * k * (2.4 - 1.4 * slam), GOLD,
            extrude=7, extrude_color=GOLD_DEEP, stroke=3,
        )

        reveal = seg(e, t + 0.55, t + 0.8)
        if reveal <= 0:
            return
        final_winner = state.final_winner
        if state.local_player:
            won = final_winner == state.local_player
            message = "KAMU MENANG!" if won else "KAMU KALAH"
            color = TEAM[final_winner][0] if won else FX_MUTED
        else:
            message, color = f"PEMAIN {final_winner} MENANG!", TEAM[final_winner][0]
        self._text(
            self.cx, by + self.band_h * 0.62, message,
            30 * k * (1.4 - 0.4 * ease_out_back(reveal)), color,
            extrude=3, stroke=2,
        )

        cx, cy = self.center_c
        scores = state.scores_after
        size = 80 * k * (1.3 - 0.3 * ease_out_back(reveal))
        self._text(
            cx - 62 * k, cy, str(scores[1]), size, P1_COLOR,
            extrude=4, extrude_color=P1_DEEP,
        )
        self._text(cx, cy, "-", size * 0.8, FX_TEXT)
        self._text(
            cx + 62 * k, cy, str(scores[2]), size, P2_COLOR,
            extrude=4, extrude_color=P2_DEEP,
        )

    def _draw_flash_frame(self) -> None:
        """Inverted 'hit frame' used by fighting games at the moment of impact."""
        canvas, k = self.canvas, self.k
        self._bg = WHITE
        canvas.create_rectangle(
            -80, -80, self.w + 80, self.h + 80, fill=WHITE, outline="",
        )
        cx, cy = self.center_c
        reach = math.hypot(self.w, self.h)
        rng = random.Random(self._spike_seed)
        for i in range(14):
            angle = math.tau * i / 14 + rng.uniform(-0.15, 0.15)
            spread = rng.uniform(0.03, 0.07)
            inner = rng.uniform(0.04, 0.12) * reach
            canvas.create_polygon(
                cx + math.cos(angle - spread) * reach,
                cy + math.sin(angle - spread) * reach,
                cx + math.cos(angle + spread) * reach,
                cy + math.sin(angle + spread) * reach,
                cx + math.cos(angle) * inner, cy + math.sin(angle) * inner,
                fill=INK, outline="",
            )
        for player in (1, 2):
            x1, y1, x2, y2 = self.boxes[player]
            canvas.create_rectangle(
                x1, y1, x2, y2, fill=WHITE, outline=INK,
                width=max(3, round(5 * k)),
            )

    def _apply_shake(self, raw: float, e: float) -> None:
        k = self.k
        amplitude = 0.0
        if self.mode != "countdown_only":
            if raw >= self.T_IMPACT:
                amplitude += 18 * k * math.exp(-(e - self.T_IMPACT) * 12)
            for i in range(self.token_count):
                age = e - self.hit_time(i)
                if age >= 0:
                    amplitude += 7 * k * math.exp(-age * 16)
        slam_at = self.T_NEXT + 0.1 if self.state.match_over else self.T_GO
        if self.mode != "point_only" and e >= slam_at:
            amplitude += 9 * k * math.exp(-(e - slam_at) * 14)
        if amplitude < 0.4:
            return
        self.canvas.move(
            "all",
            math.sin(raw * 97) * amplitude,
            math.cos(raw * 83) * amplitude * 0.7,
        )
