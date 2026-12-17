"""Standalone demo of the arcade "Block Clash" point-steal animation.

Run from oamp-gamev3_feature:
    python preview_point_steal_animation.py

Keyboard shortcuts in the demo:
    1 / 2  -> Pemain 1 / Pemain 2 memenangkan rally saat ini
    S      -> toggle slow motion (0.3x)
    M      -> toggle SFX aktif / mute
    R      -> reset skenario
"""

from __future__ import annotations

import tkinter as tk

import customtkinter

from ui.arcade_fx import (
    ArcadeAudioPlayer,
    ArcadeClashFX,
    ClashState,
    FX_BG,
    round_point_value,
)
from ui.theme import CLR, FONT, apply_ctk_theme


TOTAL_ROUNDS = 8
# Demo starts at 3-3 after 6 rallies so Pola 7 -> Pola 8 (5-3 win or 4-4 tie-break x2) is quick to test.
START_SCORES = {1: 3, 2: 3}
START_HISTORY = [1, 2, 1, 2, 1, 2]
PERSPECTIVES = {"Netral": 0, "Layar P1": 1, "Layar P2": 2}


class PointStealDemo(customtkinter.CTk):
    def __init__(self) -> None:
        apply_ctk_theme()
        super().__init__()
        self.title("OAMP | Block Clash Arcade Animation")
        self.geometry("1100x780")
        self.minsize(860, 640)
        self.configure(fg_color=CLR.BG)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self.scores = dict(START_SCORES)
        self.history = list(START_HISTORY)
        self.fx: ArcadeClashFX | None = None
        self._final_fx: ArcadeClashFX | None = None
        self.audio = ArcadeAudioPlayer()

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        header = customtkinter.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=28, pady=(18, 6))
        customtkinter.CTkLabel(
            header, text="BLOCK CLASH", font=(FONT.P, 27, "bold"),
            text_color=CLR.TEXT,
        ).pack(anchor="w")
        customtkinter.CTkLabel(
            header,
            text="Satu pola. Dua pemain. Siapa cepat, dia merebut poin.",
            font=(FONT.P, 14), text_color=CLR.MUTED,
        ).pack(anchor="w", pady=(1, 0))

        self.canvas = tk.Canvas(
            self, bg=FX_BG, highlightthickness=0, bd=0, height=460,
        )
        self.canvas.grid(row=1, column=0, sticky="nsew", padx=16, pady=8)
        self.canvas.bind("<Configure>", self._on_canvas_resize)

        controls = customtkinter.CTkFrame(self, fg_color="transparent")
        controls.grid(row=2, column=0, sticky="ew", padx=28, pady=(4, 4))
        for column in range(5):
            controls.grid_columnconfigure(column, weight=1)
        style = {"height": 44, "font": (FONT.P, 14, "bold"), "corner_radius": 12}
        self._point_buttons: list[tuple[customtkinter.CTkButton, int]] = []
        for column, (player, points, color, hover) in enumerate((
            (1, 1, CLR.ACCENT, CLR.ACCENT2),
            (1, 2, CLR.ACCENT, CLR.ACCENT2),
            (2, 1, CLR.DANGER, CLR.DANGER_HOVER),
            (2, 2, CLR.DANGER, CLR.DANGER_HOVER),
        )):
            label = (
                f"P{player} +1 POIN" if points == 1
                else f"P{player} +2 (FINAL x2)"
            )
            button = customtkinter.CTkButton(
                controls, text=label, fg_color=color, hover_color=hover,
                command=lambda p=player, v=points: self.start_animation(p, v),
                **style,
            )
            button.grid(row=0, column=column, sticky="ew", padx=4)
            self._point_buttons.append((button, points))
        self.reset_button = customtkinter.CTkButton(
            controls, text="RESET (3-3, POLA 7)", fg_color=CLR.CARD,
            hover_color=CLR.SUBTLE_BG, command=self.reset_scores, **style,
        )
        self.reset_button.grid(row=0, column=4, sticky="ew", padx=(4, 0))

        options = customtkinter.CTkFrame(self, fg_color="transparent")
        options.grid(row=3, column=0, sticky="ew", padx=28, pady=(4, 0))
        customtkinter.CTkLabel(
            options, text="Sudut pandang:", font=(FONT.P, 13), text_color=CLR.MUTED,
        ).pack(side="left", padx=(4, 8))
        self.perspective = customtkinter.CTkSegmentedButton(
            options, values=list(PERSPECTIVES), command=self._on_option_change,
        )
        self.perspective.set("Netral")
        self.perspective.pack(side="left")
        self.slowmo = customtkinter.CTkCheckBox(
            options, text="Slow motion 0.3x (S)", command=self._on_option_change,
        )
        self.slowmo.pack(side="left", padx=18)
        self.sfx_enabled = customtkinter.CTkCheckBox(
            options, text="SFX Aktif (M)", command=self._on_sfx_toggle,
        )
        self.sfx_enabled.select()
        self.sfx_enabled.pack(side="left", padx=(0, 12))

        self.status = customtkinter.CTkLabel(
            self, text="", font=(FONT.P, 13), text_color=CLR.MUTED,
        )
        self.status.grid(row=4, column=0, sticky="ew", padx=20, pady=(6, 12))

        self.bind("1", lambda _e: self._quick_win(1))
        self.bind("2", lambda _e: self._quick_win(2))
        self.bind("r", lambda _e: self.reset_scores())
        self.bind("s", lambda _e: self.slowmo.toggle())
        self.bind("m", lambda _e: self._toggle_sfx())

        self._update_controls()
        self._set_guide_status()
        self.after_idle(self._draw_idle)

    # ── state helpers ─────────────────────────────────────────────────────
    @property
    def round_num(self) -> int:
        return len(self.history) + 1

    def _local_player(self) -> int:
        return PERSPECTIVES.get(self.perspective.get(), 0)

    def _draw_idle(self) -> None:
        if self.fx is not None:
            return
        if self._final_fx is not None:
            self._final_fx.state.local_player = self._local_player()
            self._final_fx.render(self._final_fx.duration)
            return
        state = ClashState(
            winner=0,
            scores_before=dict(self.scores),
            local_player=self._local_player(),
            round_num=self.round_num,
            total_rounds=TOTAL_ROUNDS,
            history=list(self.history),
        )
        ArcadeClashFX(self.canvas, state).render(0.0)

    def _on_canvas_resize(self, _event: tk.Event) -> None:
        self._draw_idle()

    def _on_option_change(self, *_args) -> None:
        self._draw_idle()

    def _on_sfx_toggle(self) -> None:
        self.audio.set_muted(not bool(self.sfx_enabled.get()))

    def _toggle_sfx(self) -> None:
        self.sfx_enabled.toggle()
        self._on_sfx_toggle()

    @property
    def match_finished(self) -> bool:
        if len(self.history) >= 9:
            return True
        if len(self.history) == 8:
            return self.scores[1] != self.scores[2]
        return False

    def _set_guide_status(self) -> None:
        if self.match_finished:
            text = "Pertandingan selesai. Tekan RESET untuk mengulang."
        elif self.round_num == 9:
            text = "Tie-Break (Pola 9, nilai 2 poin): pilih P1 +2 atau P2 +2."
        else:
            text = (
                f"Pola {self.round_num}: pilih pemenang rally "
                f"(tombol atau tekan 1 / 2)."
            )
        self.status.configure(text=text, text_color=CLR.MUTED)

    def _update_controls(self) -> None:
        playing = self.fx is not None
        for button, points in self._point_buttons:
            allowed = (
                not playing and not self.match_finished
                and points == round_point_value(self.round_num, TOTAL_ROUNDS)
            )
            button.configure(state="normal" if allowed else "disabled")
        self.reset_button.configure(state="disabled" if playing else "normal")

    # ── actions ───────────────────────────────────────────────────────────
    def _quick_win(self, player: int) -> None:
        if not self.match_finished:
            self.start_animation(
                player, round_point_value(self.round_num, TOTAL_ROUNDS),
            )

    def start_animation(self, winner: int, point_value: int = 1) -> None:
        if self.fx is not None or self.match_finished:
            return
        if point_value != round_point_value(self.round_num, TOTAL_ROUNDS):
            return
        state = ClashState(
            winner=winner,
            point_value=point_value,
            scores_before=dict(self.scores),
            local_player=self._local_player(),
            round_num=self.round_num,
            total_rounds=9 if self.round_num >= 9 else TOTAL_ROUNDS,
            history=list(self.history),
        )
        self.fx = ArcadeClashFX(self.canvas, state, on_event=self._on_fx_event)
        self._update_controls()
        self.status.configure(text="...", text_color=CLR.GOLD)
        speed = 0.3 if self.slowmo.get() else 1.0
        self.fx.play(on_done=lambda: self._finish(state), speed=speed)

    def _on_fx_event(self, name: str) -> None:
        state = self.fx.state if self.fx else None
        if state is None:
            return
        if self.sfx_enabled.get():
            self.audio.play_event(name, state)

        if name == "windup":
            text = "SIAPA LEBIH CEPAT..."
        elif name == "impact":
            text = f"Pemain {state.winner} lebih cepat!"
        elif name == "combo":
            text = f"COMBO x{state.streak}!"
        elif name.startswith("token"):
            text = f"PEMAIN {state.winner} MEREBUT {state.point_value} POIN!"
        elif name == "round_card":
            text = f"Bersiap untuk Pola {state.round_num + 1}..."
        elif name in ("ready", "set"):
            text = f"Pola {state.round_num + 1}: {name.upper()}..."
        elif name == "go":
            text = f"Pola {state.round_num + 1} dimulai."
        else:
            winner = state.final_winner
            text = f"Pemain {winner} memenangkan pertandingan!"
        self.status.configure(text=text, text_color=CLR.GOLD)

    def _finish(self, state: ClashState) -> None:
        self.scores = dict(state.scores_after)
        self.history.append(state.winner)
        if state.match_over:
            self._final_fx = self.fx
        self.fx = None
        self._update_controls()
        self._set_guide_status()
        self._draw_idle()

    def reset_scores(self) -> None:
        if self.fx is not None:
            return
        self.scores = dict(START_SCORES)
        self.history = list(START_HISTORY)
        self._final_fx = None
        self._update_controls()
        self._set_guide_status()
        self._draw_idle()

    def _on_close(self) -> None:
        if self.fx is not None:
            self.fx.cancel()
        self.audio.close()
        self.destroy()


if __name__ == "__main__":
    PointStealDemo().mainloop()
