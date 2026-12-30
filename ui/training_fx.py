"""Training-mode visual feedback: escalating combo micro-toast, celebration overlay, and trend chart."""

from __future__ import annotations

import math
import random
import time
import tkinter as tk
from dataclasses import dataclass
from typing import Callable

import customtkinter

from core.training_progress import TrainingSummary
from ui.arcade_fx import (
    ARCADE_FONT,
    ArcadeAudioPlayer,
    CONFETTI_COLORS,
    FX_BG,
    FX_PANEL,
    FX_TEXT,
    GOLD,
    WHITE,
    clamp01,
    ease_in,
    ease_out,
    ease_out_back,
    lerp,
    mix,
    seg,
)
from ui.theme import CLR, FONT, RADIUS


@dataclass(frozen=True)
class ComboToastSpec:
    tier: int
    streak: int
    title: str
    subtitle: str
    speed_tag: str
    accent_color: str
    bg_color: str
    width: int
    height: int
    duration_s: float
    particles: int
    rings: int
    shake_px: float
    has_flash: bool
    has_speed_lines: bool
    has_confetti: bool
    full_confetti: bool
    use_arcade_font: bool
    sfx_clips: tuple[str, ...]


def combo_toast_spec(
    streak: int,
    elapsed: float,
    level: int,
    max_level: int = 8,
) -> ComboToastSpec:
    """Return an escalating combo toast specification for a completed training level."""
    speed_tag = f"⚡ KILAT {elapsed:.1f} dtk" if elapsed < 10.0 else ""

    if streak <= 1:
        return ComboToastSpec(
            tier=1,
            streak=max(1, streak),
            title="✓ POLA TUNTAS",
            subtitle=f"Level {level} · {elapsed:.1f} dtk",
            speed_tag=speed_tag,
            accent_color=CLR.SUCCESS,
            bg_color="#13261D",
            width=440,
            height=112,
            duration_s=1.15,
            particles=10,
            rings=0,
            shake_px=0.0,
            has_flash=False,
            has_speed_lines=False,
            has_confetti=False,
            full_confetti=False,
            use_arcade_font=False,
            sfx_clips=(),
        )

    if streak == 2:
        return ComboToastSpec(
            tier=2,
            streak=2,
            title="🔥 2× BERUNTUN!",
            subtitle=f"MULAI PANAS! · {elapsed:.1f} dtk",
            speed_tag=speed_tag,
            accent_color=CLR.ACCENT2,
            bg_color="#112236",
            width=470,
            height=118,
            duration_s=1.30,
            particles=18,
            rings=1,
            shake_px=2.0,
            has_flash=False,
            has_speed_lines=False,
            has_confetti=False,
            full_confetti=False,
            use_arcade_font=False,
            sfx_clips=("04_coin_1.wav", "06_combo_streak.wav"),
        )

    if streak in (3, 4):
        sub = "ON FIRE!" if streak == 3 else "TAK TERHENTIKAN!"
        return ComboToastSpec(
            tier=3,
            streak=streak,
            title=f"⚡ {streak}× COMBO!",
            subtitle=f"{sub} · {elapsed:.1f} dtk",
            speed_tag=speed_tag,
            accent_color=GOLD,
            bg_color="#241D0E",
            width=510,
            height=126,
            duration_s=1.45,
            particles=32,
            rings=2,
            shake_px=4.5,
            has_flash=True,
            has_speed_lines=False,
            has_confetti=False,
            full_confetti=False,
            use_arcade_font=True,
            sfx_clips=("05_coin_2_double.wav", "06_combo_streak.wav"),
        )

    if streak in (5, 6):
        title = "💥 5× SUPER COMBO!" if streak == 5 else "🚀 6× MEGA COMBO!"
        sub = "MENYALA!" if streak == 5 else "LUAR BIASA!"
        return ComboToastSpec(
            tier=4,
            streak=streak,
            title=title,
            subtitle=f"{sub} · {elapsed:.1f} dtk",
            speed_tag=speed_tag,
            accent_color="#FF8C42",
            bg_color="#2A160D",
            width=545,
            height=134,
            duration_s=1.60,
            particles=48,
            rings=2,
            shake_px=7.0,
            has_flash=True,
            has_speed_lines=True,
            has_confetti=True,
            full_confetti=False,
            use_arcade_font=True,
            sfx_clips=("02_impact_win.wav", "06_combo_streak.wav"),
        )

    is_sweep = level >= max_level
    title = f"🏆 {streak}× SAPU BERSIH!" if is_sweep else f"👑 {streak}× ULTRA COMBO!"
    return ComboToastSpec(
        tier=5,
        streak=streak,
        title=title,
        subtitle=f"PERFORMA PUNCAK! · {elapsed:.1f} dtk",
        speed_tag=speed_tag,
        accent_color=GOLD,
        bg_color="#2B1F09",
        width=580,
        height=144,
        duration_s=1.80,
        particles=64,
        rings=3,
        shake_px=9.5,
        has_flash=True,
        has_speed_lines=True,
        has_confetti=True,
        full_confetti=True,
        use_arcade_font=True,
        sfx_clips=("02_impact_win.wav", "06_combo_streak.wav"),
    )


def skip_toast_spec(level: int) -> ComboToastSpec:
    """Return a supportive neutral toast when a level is skipped in training mode."""
    return ComboToastSpec(
        tier=0,
        streak=0,
        title="↷ POLA DILEWATI",
        subtitle=f"Level {level} · Lanjut ke pola berikutnya",
        speed_tag="",
        accent_color=CLR.MUTED,
        bg_color=FX_PANEL,
        width=420,
        height=104,
        duration_s=1.0,
        particles=0,
        rings=0,
        shake_px=0.0,
        has_flash=False,
        has_speed_lines=False,
        has_confetti=False,
        full_confetti=False,
        use_arcade_font=False,
        sfx_clips=(),
    )


class TrainingComboToast:
    """Non-blocking floating canvas overlay for hyperbolic combo feedback."""

    FRAME_MS = 16

    def __init__(self, master: tk.Misc) -> None:
        self._master = master
        self._canvas = tk.Canvas(
            master,
            highlightthickness=0,
            bd=0,
            bg=CLR.BG,
        )
        self._job: str | None = None
        self._spec: ComboToastSpec | None = None
        self._t0 = 0.0
        self._particles: list[tuple[float, float, float, str]] = []
        self._confetti: list[tuple[float, float, float, float, str, float]] = []

    def show(self, spec: ComboToastSpec, audio: ArcadeAudioPlayer | None = None) -> None:
        self.cancel()
        if not self._master.winfo_exists():
            return

        self._spec = spec
        rng = random.Random(spec.streak * 997 + spec.tier * 131 + int(time.monotonic() * 100))
        palette = (spec.accent_color, GOLD, WHITE, CLR.SUCCESS)
        self._particles = [
            (
                rng.uniform(0, math.tau),
                rng.uniform(0.45, 1.0),
                rng.uniform(2.0, 5.5),
                rng.choice(palette),
            )
            for _ in range(spec.particles)
        ]
        confetti_count = 36 if spec.full_confetti else (20 if spec.has_confetti else 0)
        self._confetti = [
            (
                rng.choice((-1.0, 1.0)) * rng.uniform(0.15, 0.45),
                rng.uniform(-0.25, 0.25),
                rng.uniform(45.0, 130.0),
                rng.uniform(-60.0, 40.0),
                rng.choice(CONFETTI_COLORS),
                rng.uniform(4.0, 8.0),
            )
            for _ in range(confetti_count)
        ]

        if audio is not None:
            for clip in spec.sfx_clips:
                audio.play_clip(clip)

        self._canvas.configure(width=spec.width, height=spec.height, bg=CLR.BG)
        self._canvas.place(relx=0.5, rely=0.92, anchor="s")
        tk.Misc.lift(self._canvas)
        self._t0 = time.perf_counter()
        self._tick()

    def cancel(self) -> None:
        if self._job is not None:
            try:
                self._canvas.after_cancel(self._job)
            except tk.TclError:
                pass
            self._job = None
        try:
            if self._canvas.winfo_exists():
                self._canvas.place_forget()
        except tk.TclError:
            pass

    def _tick(self) -> None:
        spec = self._spec
        if spec is None or not self._canvas.winfo_exists():
            self._job = None
            return
        elapsed = time.perf_counter() - self._t0
        if elapsed >= spec.duration_s:
            self.cancel()
            return
        self._render(elapsed, spec)
        self._job = self._canvas.after(self.FRAME_MS, self._tick)

    def _render(self, t: float, spec: ComboToastSpec) -> None:
        c = self._canvas
        c.delete("all")
        w = float(spec.width)
        h = float(spec.height)
        cx = w / 2.0
        cy = h / 2.0

        enter_p = seg(t, 0.0, 0.22)
        exit_p = seg(t, spec.duration_s - 0.24, spec.duration_s)
        pop = ease_out_back(enter_p, 1.9) if spec.tier >= 2 else ease_out(enter_p)
        alpha = 1.0 - ease_in(exit_p)

        shake_amp = spec.shake_px * (1.0 - seg(t, 0.0, 0.35))
        sx = math.sin(t * 95.0) * shake_amp if shake_amp > 0.1 else 0.0
        sy = math.cos(t * 78.0) * shake_amp * 0.6 if shake_amp > 0.1 else 0.0
        cx += sx
        cy += sy

        pad_x = 24.0
        pad_y = 14.0
        scale = lerp(0.84, 1.0, pop) * lerp(0.95, 1.0, alpha)
        card_w = (w - pad_x * 2) * scale
        card_h = (h - pad_y * 2) * scale
        x0 = cx - card_w / 2.0
        y0 = cy - card_h / 2.0
        x1 = cx + card_w / 2.0
        y1 = cy + card_h / 2.0

        bg_fill = mix(CLR.BG, spec.bg_color, alpha)
        border_fill = mix(CLR.BG, spec.accent_color, alpha)
        if spec.has_flash and t < 0.07:
            bg_fill = mix(bg_fill, WHITE, 0.45)

        # Card shadow + body
        c.create_rectangle(
            x0 + 2, y0 + 4, x1 + 2, y1 + 4,
            fill=mix(CLR.BG, "#000000", 0.55 * alpha), outline="",
        )
        c.create_rectangle(
            x0, y0, x1, y1,
            fill=bg_fill, outline=border_fill, width=2 if spec.tier < 3 else 3,
        )

        # Radiant speed-lines (Tier 4-5)
        if spec.has_speed_lines:
            line_alpha = alpha * 0.55
            line_col = mix(bg_fill, spec.accent_color, line_alpha)
            for idx in range(12):
                ang = (idx / 12.0) * math.tau + t * 0.8
                r0 = 26.0
                r1 = min(card_w, card_h) * 0.52
                c.create_line(
                    cx + math.cos(ang) * r0,
                    cy + math.sin(ang) * r0 * 0.45,
                    cx + math.cos(ang) * r1,
                    cy + math.sin(ang) * r1 * 0.45,
                    fill=line_col,
                    width=2,
                )

        # Shockwave rings (Tier 2-5)
        for r_idx in range(spec.rings):
            rt = seg(t, r_idx * 0.06, r_idx * 0.06 + 0.48)
            if 0.0 < rt < 1.0:
                rx = lerp(18.0, card_w * 0.48, ease_out(rt))
                ry = lerp(10.0, card_h * 0.58, ease_out(rt))
                ring_col = mix(bg_fill, spec.accent_color, (1.0 - rt) * 0.85 * alpha)
                c.create_oval(cx - rx, cy - ry, cx + rx, cy + ry, outline=ring_col, width=2)

        # Burst particles
        pt_progress = seg(t, 0.02, 0.65)
        if 0.0 < pt_progress < 1.0:
            fade = (1.0 - pt_progress) * alpha
            for ang, speed_mul, size, p_col in self._particles:
                dist = ease_out(pt_progress) * (card_w * 0.46) * speed_mul
                px = cx + math.cos(ang) * dist
                py = cy + math.sin(ang) * dist * 0.52
                col = mix(CLR.BG, p_col, fade)
                r = size * (1.0 - pt_progress * 0.45)
                c.create_oval(px - r, py - r, px + r, py + r, fill=col, outline="")

        # Confetti bursts (Tier 4-5)
        if self._confetti:
            cf_t = clamp01(t / max(0.2, spec.duration_s * 0.85))
            cf_fade = (1.0 - seg(cf_t, 0.65, 1.0)) * alpha
            for ox, oy, vx, vy, c_col, sz in self._confetti:
                px = cx + ox * card_w + vx * cf_t
                py = cy + oy * card_h + vy * cf_t + 95.0 * (cf_t ** 2)
                col = mix(CLR.BG, c_col, cf_fade)
                c.create_rectangle(px - sz * 0.5, py - sz * 0.35, px + sz * 0.5, py + sz * 0.35, fill=col, outline="")

        # Typography
        title_font = (ARCADE_FONT, 22 if spec.tier >= 4 else 19) if spec.use_arcade_font else (FONT.P, 18, "bold")
        title_col = mix(bg_fill, WHITE if spec.tier >= 3 else spec.accent_color, alpha)
        sub_col = mix(bg_fill, FX_TEXT, alpha * 0.9)

        title_y = cy - 12 if spec.speed_tag else cy - 10
        c.create_text(cx, title_y, text=spec.title, fill=title_col, font=title_font)

        sub_text = f"{spec.subtitle}   ·   {spec.speed_tag}" if spec.speed_tag else spec.subtitle
        c.create_text(cx, cy + 18, text=sub_text, fill=sub_col, font=(FONT.P, 11, "bold"))


class TrainingCelebrationOverlay:
    """Full-window animated celebration overlay after completing a training session."""

    DURATION_S = 2.1
    FRAME_MS = 16

    def __init__(self, master: tk.Misc) -> None:
        self._master = master
        self._canvas = tk.Canvas(
            master,
            highlightthickness=0,
            bd=0,
            bg=FX_BG,
        )
        self._job: str | None = None
        self._on_done: Callable[[], None] | None = None
        self._done_called = False
        self._t0 = 0.0
        self._title = "LATIHAN SELESAI!"
        self._subtitle = ""
        self._confetti: list[tuple[float, float, float, float, str, float]] = []
        self._canvas.bind("<Button-1>", lambda _e: self._finish())

    def play(
        self,
        title: str,
        subtitle: str,
        audio: ArcadeAudioPlayer | None = None,
        on_done: Callable[[], None] | None = None,
    ) -> None:
        self.cancel()
        if not self._master.winfo_exists():
            if on_done:
                on_done()
            return

        self._title = title
        self._subtitle = subtitle
        self._on_done = on_done
        self._done_called = False

        rng = random.Random(int(time.monotonic() * 1000))
        self._confetti = [
            (
                rng.uniform(0.05, 0.95),
                rng.uniform(-0.35, 0.15),
                rng.uniform(-0.08, 0.08),
                rng.uniform(0.38, 0.72),
                rng.choice(CONFETTI_COLORS),
                rng.uniform(6.0, 12.0),
            )
            for _ in range(85)
        ]

        if audio is not None:
            audio.play_clip("11_match_win_fanfare.wav")

        self._canvas.place(relx=0, rely=0, relwidth=1, relheight=1)
        tk.Misc.lift(self._canvas)
        self._t0 = time.perf_counter()
        self._tick()

    def cancel(self) -> None:
        if self._job is not None:
            try:
                self._canvas.after_cancel(self._job)
            except tk.TclError:
                pass
            self._job = None
        try:
            if self._canvas.winfo_exists():
                self._canvas.place_forget()
        except tk.TclError:
            pass

    def _finish(self) -> None:
        if self._done_called:
            return
        self._done_called = True
        cb = self._on_done
        self._on_done = None
        self.cancel()
        if cb is not None:
            cb()

    def _tick(self) -> None:
        if not self._canvas.winfo_exists():
            self._job = None
            return
        t = time.perf_counter() - self._t0
        if t >= self.DURATION_S:
            self._finish()
            return
        self._render(t)
        self._job = self._canvas.after(self.FRAME_MS, self._tick)

    def _render(self, t: float) -> None:
        c = self._canvas
        c.delete("all")
        w = max(float(c.winfo_width()), 640.0)
        h = max(float(c.winfo_height()), 420.0)
        cx, cy = w / 2.0, h / 2.0

        fade_in = seg(t, 0.0, 0.25)
        fade_out = 1.0 - ease_in(seg(t, self.DURATION_S - 0.30, self.DURATION_S))
        alpha = fade_in * fade_out

        # Soft radial glow
        for step, radius in ((0.2, 220), (0.45, 145), (0.75, 85)):
            col = mix(FX_BG, CLR.ACCENT, step * 0.35 * alpha)
            c.create_oval(cx - radius, cy - radius, cx + radius, cy + radius, fill=col, outline="")

        # Confetti rain
        for x0, y0, vx, vy, col_hex, sz in self._confetti:
            px = (x0 + vx * t) * w
            py = (y0 + vy * t) * h
            if -20 <= py <= h + 20:
                c.create_rectangle(
                    px - sz * 0.5, py - sz * 0.35,
                    px + sz * 0.5, py + sz * 0.35,
                    fill=mix(FX_BG, col_hex, alpha), outline="",
                )

        # Bouncing gold badge
        pop = ease_out_back(seg(t, 0.05, 0.45), 2.1)
        badge_r = 46.0 * pop
        badge_y = cy - 64.0
        c.create_oval(
            cx - badge_r, badge_y - badge_r,
            cx + badge_r, badge_y + badge_r,
            fill=mix(FX_BG, GOLD, alpha),
            outline=mix(FX_BG, WHITE, alpha),
            width=3,
        )
        c.create_text(
            cx, badge_y,
            text="🏆",
            fill=FX_BG,
            font=(FONT.P, max(12, int(34 * pop))),
        )

        # Title + subtitle + skip hint
        c.create_text(
            cx, cy + 20,
            text=self._title,
            fill=mix(FX_BG, WHITE, alpha),
            font=(ARCADE_FONT, 38),
        )
        if self._subtitle:
            c.create_text(
                cx, cy + 68,
                text=self._subtitle,
                fill=mix(FX_BG, GOLD, alpha),
                font=(FONT.P, 18, "bold"),
            )
        c.create_text(
            cx, h - 32,
            text="Klik di mana saja untuk lihat hasil",
            fill=mix(FX_BG, CLR.MUTED, alpha * 0.8),
            font=(FONT.P, 11),
        )


class SessionTrendChart(customtkinter.CTkFrame):
    """Cross-session average-time trend chart rendered on tk.Canvas with draw-in animation."""

    ANIM_DURATION_S = 0.60
    FRAME_MS = 16

    def __init__(self, master, summary: TrainingSummary, **kwargs) -> None:
        super().__init__(
            master,
            fg_color=CLR.CARD,
            corner_radius=RADIUS.DEFAULT,
            border_width=1,
            border_color=CLR.SUBTLE_BORDER,
            **kwargs,
        )
        self._summary = summary
        self._anim_progress = 0.0
        self._anim_job: str | None = None
        self._t0 = 0.0

        self.grid_columnconfigure(0, weight=1)

        header = customtkinter.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=18, pady=(14, 6))
        header.grid_columnconfigure(0, weight=1)

        title_col = customtkinter.CTkFrame(header, fg_color="transparent")
        title_col.grid(row=0, column=0, sticky="w")
        customtkinter.CTkLabel(
            title_col,
            text="Tren Progres Lintas Sesi",
            font=(FONT.P, 15, "bold"),
            text_color=CLR.TEXT,
            anchor="w",
        ).pack(anchor="w")
        customtkinter.CTkLabel(
            title_col,
            text="Rata-rata waktu per pola (lebih rendah = lebih cepat)",
            font=(FONT.P, 11),
            text_color=CLR.MUTED,
            anchor="w",
        ).pack(anchor="w")

        delta_text, delta_fg, delta_bg = self._delta_badge_style(summary)
        pill = customtkinter.CTkLabel(
            header,
            text=delta_text,
            font=(FONT.P, 11, "bold"),
            text_color=delta_fg,
            fg_color=delta_bg,
            corner_radius=RADIUS.PILL,
            padx=12,
            pady=5,
        )
        pill.grid(row=0, column=1, sticky="e")

        self._canvas = tk.Canvas(
            self,
            height=220,
            background=CLR.CARD,
            highlightthickness=0,
            bd=0,
        )
        self._canvas.grid(row=1, column=0, sticky="ew", padx=14, pady=(4, 14))
        self._canvas.bind("<Configure>", lambda _e: self._draw_chart())
        self.bind("<Destroy>", self._on_destroy)

        self.after(60, self._start_animation)

    @staticmethod
    def _delta_badge_style(summary: TrainingSummary) -> tuple[str, str, str]:
        if summary.is_first_session:
            return "🌱 Sesi Pertama", CLR.ACCENT2, CLR.SUBTLE_BG
        delta = summary.delta_vs_previous
        pct = summary.delta_pct_vs_previous
        if delta is None:
            return f"Sesi ke-{summary.total_sessions}", CLR.ACCENT2, CLR.SUBTLE_BG
        if delta < -0.05:
            pct_str = f" ({abs(pct):.0f}%)" if pct is not None else ""
            return f"↓ {abs(delta):.1f} dtk{pct_str} lebih cepat", CLR.SUCCESS, CLR.SUCCESS_BG
        if delta > 0.05:
            return f"↑ {delta:.1f} dtk dari sesi lalu · Tetap konsisten!", CLR.WARNING, CLR.SUBTLE_BG
        return "Stabil seperti sesi lalu", CLR.ACCENT2, CLR.SUBTLE_BG

    def _on_destroy(self, _event=None) -> None:
        if self._anim_job is not None:
            try:
                self.after_cancel(self._anim_job)
            except tk.TclError:
                pass
            self._anim_job = None

    def _start_animation(self) -> None:
        if not self.winfo_exists():
            return
        self._t0 = time.perf_counter()
        self._tick()

    def _tick(self) -> None:
        if not self.winfo_exists() or not self._canvas.winfo_exists():
            self._anim_job = None
            return
        elapsed = time.perf_counter() - self._t0
        self._anim_progress = ease_out(clamp01(elapsed / self.ANIM_DURATION_S))
        self._draw_chart()
        if elapsed < self.ANIM_DURATION_S:
            self._anim_job = self.after(self.FRAME_MS, self._tick)
        else:
            self._anim_progress = 1.0
            self._anim_job = None
            self._draw_chart()

    def _draw_chart(self) -> None:
        c = self._canvas
        if not c.winfo_exists():
            return
        c.delete("all")

        w = max(float(c.winfo_width()), 360.0)
        h = max(float(c.winfo_height()), 180.0)
        pad_l, pad_r, pad_t, pad_b = 54.0, 28.0, 26.0, 36.0
        plot_w = max(40.0, w - pad_l - pad_r)
        plot_h = max(40.0, h - pad_t - pad_b)

        points = self._summary.trend_points
        if not points:
            c.create_text(
                w / 2, h / 2,
                text="Belum ada pola yang diselesaikan pada sesi ini.",
                fill=CLR.MUTED, font=(FONT.P, 12),
            )
            return

        values = [p.average_time for p in points]
        min_v = min(values)
        max_v = max(values)
        span = max(max_v - min_v, 4.0)
        y_min = max(0.0, min_v - span * 0.25)
        y_max = max_v + span * 0.25
        if y_max <= y_min:
            y_max = y_min + 1.0

        def _y_for(val: float) -> float:
            norm = (val - y_min) / (y_max - y_min)
            return pad_t + plot_h * (1.0 - norm)

        # Horizontal gridlines + Y labels
        for step in range(4):
            frac = step / 3.0
            gy = pad_t + plot_h * (1.0 - frac)
            gval = y_min + (y_max - y_min) * frac
            c.create_line(pad_l, gy, pad_l + plot_w, gy, fill=CLR.SUBTLE_BORDER, width=1)
            c.create_text(
                pad_l - 10, gy,
                text=f"{gval:.1f}s",
                fill=CLR.MUTED, font=(FONT.P, 9), anchor="e",
            )

        # Single-session graceful state
        if len(points) == 1:
            pt = points[0]
            x1 = pad_l + plot_w * 0.25
            y1 = _y_for(pt.average_time)
            x2 = pad_l + plot_w * 0.75
            y2 = y1

            c.create_line(x1, y1, x2, y2, fill=CLR.BORDER, width=2, dash=(6, 5))
            c.create_oval(x2 - 6, y2 - 6, x2 + 6, y2 + 6, fill=CLR.CARD, outline=CLR.MUTED, width=2)
            c.create_text(x2, y2 + 22, text="Sesi 2", fill=CLR.MUTED, font=(FONT.P, 10))

            c.create_oval(x1 - 12, y1 - 12, x1 + 12, y1 + 12, fill=mix(CLR.CARD, CLR.ACCENT, 0.25), outline="")
            c.create_oval(x1 - 7, y1 - 7, x1 + 7, y1 + 7, fill=CLR.ACCENT, outline=CLR.FROST, width=2)
            c.create_text(
                x1, y1 - 18,
                text=f"Titik Awalmu: {pt.average_time:.1f}s",
                fill=CLR.TEXT, font=(FONT.P, 11, "bold"),
            )
            c.create_text(x1, pad_t + plot_h + 18, text="Sesi 1", fill=CLR.TEXT, font=(FONT.P, 10, "bold"))
            c.create_text(
                w / 2, h - 10,
                text="Selesaikan 1 sesi lagi untuk mulai melihat tren progresmu",
                fill=CLR.MUTED, font=(FONT.P, 10),
            )
            return

        # Personal best dashed line
        best_val = min(values)
        best_y = _y_for(best_val)
        c.create_line(pad_l, best_y, pad_l + plot_w, best_y, fill=CLR.GOLD_DARK, width=1, dash=(5, 4))
        c.create_text(
            pad_l + plot_w, best_y - 9,
            text=f"Rekor {best_val:.1f}s",
            fill=CLR.GOLD, font=(FONT.P, 9, "bold"), anchor="e",
        )

        # Compute node coordinates
        total_n = len(points)
        start_num = max(1, self._summary.total_sessions - total_n + 1)
        coords: list[tuple[float, float]] = []
        for idx, pt in enumerate(points):
            nx = pad_l + (idx / (total_n - 1)) * plot_w
            ny = _y_for(pt.average_time)
            coords.append((nx, ny))

        # Clip polyline by animation progress
        prog = self._anim_progress
        visible_coords: list[tuple[float, float]] = [coords[0]]
        if total_n > 1 and prog > 0:
            exact_idx = prog * (total_n - 1)
            full_idx = int(exact_idx)
            frac = exact_idx - full_idx
            for i in range(1, min(full_idx + 1, total_n)):
                visible_coords.append(coords[i])
            if full_idx < total_n - 1 and frac > 0:
                ax, ay = coords[full_idx]
                bx, by = coords[full_idx + 1]
                visible_coords.append((lerp(ax, bx, frac), lerp(ay, by, frac)))

        # Soft area fill under curve
        if len(visible_coords) >= 2:
            base_y = pad_t + plot_h
            poly = [visible_coords[0][0], base_y]
            for px, py in visible_coords:
                poly.extend([px, py])
            poly.extend([visible_coords[-1][0], base_y])
            c.create_polygon(poly, fill=mix(CLR.CARD, CLR.ACCENT, 0.22), outline="")

            flat_line = [v for pt in visible_coords for v in pt]
            c.create_line(*flat_line, fill=CLR.ACCENT2, width=3, smooth=False)

        # Draw nodes + labels
        best_idx = values.index(best_val)
        for idx, (pt, (nx, ny)) in enumerate(zip(points, coords)):
            threshold = idx / max(1, total_n - 1)
            if prog + 0.02 < threshold:
                continue

            is_best = idx == best_idx
            is_cur = pt.is_current
            node_col = CLR.GOLD if is_best else (CLR.SUCCESS if is_cur else CLR.ACCENT)
            r = 7.5 if is_cur else (6.5 if is_best else 5.0)

            if is_cur:
                c.create_oval(
                    nx - 12, ny - 12, nx + 12, ny + 12,
                    fill=mix(CLR.CARD, node_col, 0.28), outline="",
                )
            c.create_oval(nx - r, ny - r, nx + r, ny + r, fill=node_col, outline=CLR.FROST, width=2)

            label_txt = f"★ {pt.average_time:.1f}s" if is_best else f"{pt.average_time:.1f}s"
            c.create_text(
                nx, ny - 15,
                text=label_txt,
                fill=CLR.GOLD if is_best else (CLR.TEXT if is_cur else CLR.MUTED),
                font=(FONT.P, 9, "bold" if (is_cur or is_best) else "normal"),
            )

            x_lbl = "Sekarang" if is_cur else f"S{start_num + idx}"
            c.create_text(
                nx, pad_t + plot_h + 18,
                text=x_lbl,
                fill=CLR.TEXT if is_cur else CLR.MUTED,
                font=(FONT.P, 10, "bold" if is_cur else "normal"),
            )
