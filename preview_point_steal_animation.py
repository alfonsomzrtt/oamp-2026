"""Standalone CustomTkinter demo of a block-design point-steal animation."""

from __future__ import annotations

import math
import time
import tkinter as tk

import customtkinter

from ui.theme import CLR, FONT, apply_ctk_theme


BG = CLR.BG
PANEL = CLR.CARD
PANEL_DIM = CLR.SIDEBAR
TEXT = CLR.TEXT
MUTED = CLR.MUTED
P1_COLOR = CLR.ACCENT2
P2_COLOR = CLR.DANGER
GOLD = CLR.GOLD
TILE_COLORS = (CLR.GOLD, CLR.DANGER, CLR.SUCCESS, CLR.ACCENT2)
INK = "#101722"


class PointStealDemo(customtkinter.CTk):
    def __init__(self) -> None:
        apply_ctk_theme()
        super().__init__()
        self.title("OAMP | Point Steal Animation")
        self.geometry("1040x720")
        self.minsize(850, 620)
        self.configure(fg_color=BG)

        self.scores = {1: 3, 2: 3}
        self._animation: dict[str, float | int] | None = None
        self._animation_job: str | None = None
        self._awarded = False

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        header = customtkinter.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=28, pady=(22, 8))
        customtkinter.CTkLabel(
            header,
            text="BLOCK CLASH",
            font=(FONT.P, 27, "bold"),
            text_color=TEXT,
        ).pack(anchor="w")
        customtkinter.CTkLabel(
            header,
            text="Satu pola. Dua pemain. Satu poin direbut.",
            font=(FONT.P, 14),
            text_color=MUTED,
        ).pack(anchor="w", pady=(1, 0))

        self.canvas = tk.Canvas(
            self,
            bg=BG,
            highlightthickness=0,
            bd=0,
            height=440,
        )
        self.canvas.grid(row=1, column=0, sticky="nsew", padx=16, pady=8)
        self.canvas.bind("<Configure>", self._on_canvas_resize)

        controls = customtkinter.CTkFrame(self, fg_color="transparent")
        controls.grid(row=2, column=0, sticky="ew", padx=28, pady=(5, 6))
        for column in range(3):
            controls.grid_columnconfigure(column, weight=1)

        button_style = {
            "height": 46,
            "font": (FONT.P, 14, "bold"),
            "corner_radius": 12,
        }
        self.p1_button = customtkinter.CTkButton(
            controls,
            text="P1 MEREBUT POIN",
            fg_color=CLR.ACCENT,
            hover_color=CLR.ACCENT2,
            command=lambda: self.start_animation(1),
            **button_style,
        )
        self.p1_button.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self.p2_button = customtkinter.CTkButton(
            controls,
            text="P2 MEREBUT POIN",
            fg_color=CLR.DANGER,
            hover_color=CLR.DANGER_HOVER,
            command=lambda: self.start_animation(2),
            **button_style,
        )
        self.p2_button.grid(row=0, column=1, sticky="ew", padx=8)

        self.reset_button = customtkinter.CTkButton(
            controls,
            text="RESET SKOR",
            fg_color=CLR.CARD,
            hover_color=CLR.SUBTLE_BG,
            command=self.reset_scores,
            **button_style,
        )
        self.reset_button.grid(row=0, column=2, sticky="ew", padx=(8, 0))

        self.status = customtkinter.CTkLabel(
            self,
            text="Pilih pemenang untuk melihat animasi.",
            font=(FONT.P, 13),
            text_color=MUTED,
        )
        self.status.grid(row=3, column=0, sticky="ew", padx=20, pady=(3, 15))

        self._draw_scene()

    def _on_canvas_resize(self, _event: tk.Event) -> None:
        if self._animation is None:
            self._draw_scene()

    def _draw_scene(self, progress: float = 0.0) -> None:
        canvas = self.canvas
        canvas.delete("all")
        width = max(canvas.winfo_width(), 760)
        height = max(canvas.winfo_height(), 390)
        center_x = width / 2
        center_y = height * 0.53
        winner = int(self._animation["winner"]) if self._animation else 0
        loser = 3 - winner if winner else 0
        pulse = (math.sin(progress * math.pi * 8) + 1) / 2
        impact_age = max(0.0, progress - 0.18)
        impact = max(0.0, min(1.0, impact_age / 0.2))
        board_angle = (
            0.12 * math.sin(impact_age * 72) * math.exp(-impact_age * 11)
            if impact_age
            else 0.0
        )

        for x in range(24, width, 42):
            for y in range(18, height, 42):
                canvas.create_oval(
                    x, y, x + 2, y + 2,
                    fill=CLR.SUBTLE_BORDER,
                    outline="",
                )

        canvas.create_text(
            center_x,
            27,
            text="SOAL YANG SAMA",
            fill=MUTED,
            font=(FONT.P, 10, "bold"),
        )

        panel_width = width * 0.285
        panel_top = height * 0.24
        panel_bottom = height * 0.77
        left_box = (width * 0.045, panel_top, width * 0.045 + panel_width, panel_bottom)
        right_box = (width * 0.955 - panel_width, panel_top, width * 0.955, panel_bottom)

        self._draw_player_panel(
            1, left_box, P1_COLOR, winner, loser, pulse, impact,
        )
        self._draw_player_panel(
            2, right_box, P2_COLOR, winner, loser, pulse, impact,
        )

        board_size = min(150, height * 0.34)
        board_x = center_x - board_size / 2
        board_y = center_y - board_size / 2
        canvas.create_rectangle(
            board_x - 8,
            board_y - 8,
            board_x + board_size + 8,
            board_y + board_size + 8,
            fill=PANEL,
            outline=GOLD if impact else CLR.BORDER,
            width=2 + round(impact * 2),
        )

        labels = ("W", "R", "TL", "TR")
        gap = 5
        tile_size = (board_size - gap) / 2
        for index, label in enumerate(labels):
            row, col = divmod(index, 2)
            x1 = board_x + col * (tile_size + gap)
            y1 = board_y + row * (tile_size + gap)
            x2, y2 = x1 + tile_size, y1 + tile_size
            corners = (
                (x1, y1), (x2, y1), (x2, y2), (x1, y2),
            )
            rotated = [
                self._rotate_point(x, y, center_x, center_y, board_angle)
                for x, y in corners
            ]
            color = TILE_COLORS[index]
            canvas.create_polygon(
                *[coordinate for point in rotated for coordinate in point],
                fill=color,
                outline=TEXT,
                width=1,
            )
            text_x, text_y = self._rotate_point(
                x1 + tile_size / 2,
                y1 + tile_size / 2,
                center_x,
                center_y,
                board_angle,
            )
            canvas.create_text(
                text_x,
                text_y,
                text=label,
                fill=INK,
                font=(FONT.P, 16, "bold"),
            )

        self._draw_impact_burst(center_x, center_y, progress, winner)

        if winner:
            self._draw_point_trail(
                winner, progress, center_x, center_y, board_size,
                panel_top, left_box, right_box,
            )

        stamp = max(0.0, 1 - abs(progress - 0.72) / 0.16)
        if winner and stamp > 0.05:
            stamp_size = round(14 + 42 * stamp)
            for dx, dy in ((-2, 0), (2, 0), (0, -2), (0, 2)):
                canvas.create_text(
                    center_x + dx,
                    center_y + dy,
                    text="POINT!",
                    fill=BG,
                    font=(FONT.P, stamp_size, "bold"),
                )
            canvas.create_text(
                center_x,
                center_y,
                text="POINT!",
                fill=GOLD,
                font=(FONT.P, stamp_size, "bold"),
            )
        else:
            canvas.create_text(
                center_x,
                height * 0.84,
                text="POLA:  W  /  R  /  TL  /  TR",
                fill=TEXT,
                font=(FONT.M, 12, "bold"),
            )

        if impact_age:
            shake_decay = math.exp(-impact_age * 18)
            shake_x = math.sin(impact_age * 115) * 13 * shake_decay
            shake_y = math.cos(impact_age * 93) * 8 * shake_decay
            canvas.move("all", shake_x, shake_y)

    @staticmethod
    def _rotate_point(
        x: float,
        y: float,
        center_x: float,
        center_y: float,
        angle: float,
    ) -> tuple[float, float]:
        dx, dy = x - center_x, y - center_y
        return (
            center_x + dx * math.cos(angle) - dy * math.sin(angle),
            center_y + dx * math.sin(angle) + dy * math.cos(angle),
        )

    def _draw_impact_burst(
        self,
        center_x: float,
        center_y: float,
        progress: float,
        winner: int,
    ) -> None:
        age = (progress - 0.18) / 0.5
        if not winner or not 0 <= age <= 1:
            return

        canvas = self.canvas
        team_color = P1_COLOR if winner == 1 else P2_COLOR

        for ring_index in range(2):
            ring_age = max(0.0, min(1.0, age * 1.35 - ring_index * 0.24))
            if ring_age <= 0:
                continue
            radius = 30 + ring_age * 205
            canvas.create_oval(
                center_x - radius,
                center_y - radius * 0.58,
                center_x + radius,
                center_y + radius * 0.58,
                outline=team_color if ring_index else GOLD,
                width=max(1, round(4 * (1 - ring_age))),
            )

        for index in range(36):
            angle = (2 * math.pi * index / 36) + 0.08 * math.sin(index * 2.4)
            speed = 105 + 62 * (0.5 + 0.5 * math.sin(index * 4.1))
            distance = speed * age
            gravity = 76 * age * age
            x = center_x + math.cos(angle) * distance
            y = center_y + math.sin(angle) * distance + gravity
            tail_distance = max(0.0, distance - 15 * (1 - age * 0.35))
            tail_x = center_x + math.cos(angle) * tail_distance
            tail_y = center_y + math.sin(angle) * tail_distance + gravity * 0.82
            color = (team_color, GOLD, *TILE_COLORS)[index % (2 + len(TILE_COLORS))]
            canvas.create_line(
                tail_x,
                tail_y,
                x,
                y,
                fill=color,
                width=2 if index % 3 else 3,
            )

            shard_size = 2 + (index % 4)
            shard_angle = angle + age * 4
            points = []
            for corner in range(4):
                corner_angle = shard_angle + corner * math.pi / 2
                points.extend((
                    x + math.cos(corner_angle) * shard_size,
                    y + math.sin(corner_angle) * shard_size,
                ))
            canvas.create_polygon(points, fill=color, outline="")

    def _draw_player_panel(
        self,
        player: int,
        box: tuple[float, float, float, float],
        color: str,
        winner: int,
        loser: int,
        pulse: float,
        impact: float,
    ) -> None:
        canvas = self.canvas
        x1, y1, x2, y2 = box
        is_winner = player == winner
        is_loser = player == loser
        fill = PANEL_DIM if is_loser and impact > 0.15 else PANEL
        outline = color if is_winner else CLR.BORDER
        outline_width = 2 + round(pulse * 3 * impact) if is_winner else 2

        canvas.create_rectangle(
            x1, y1, x2, y2,
            fill=fill,
            outline=outline,
            width=outline_width,
        )
        canvas.create_rectangle(
            x1 + 1, y1 + 1, x2 - 1, y1 + 11,
            fill=color if not is_loser or impact < 0.15 else CLR.BORDER,
            outline="",
        )
        canvas.create_text(
            (x1 + x2) / 2,
            y1 + 39,
            text=f"PEMAIN {player}",
            fill=color if not is_loser or impact < 0.15 else MUTED,
            font=(FONT.P, 13, "bold"),
        )
        score = self.scores[player]
        canvas.create_text(
            (x1 + x2) / 2,
            y1 + 98,
            text=str(score),
            fill=TEXT if not is_loser or impact < 0.15 else MUTED,
            font=(FONT.P, 48, "bold"),
        )
        canvas.create_text(
            (x1 + x2) / 2,
            y1 + 135,
            text="POIN",
            fill=MUTED,
            font=(FONT.P, 9, "bold"),
        )

        if is_winner and impact > 0:
            radius = 30 + pulse * 34 * impact
            cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
            canvas.create_oval(
                cx - radius, cy - radius, cx + radius, cy + radius,
                outline=color,
                width=2,
            )
            if self._awarded:
                canvas.create_text(
                    cx,
                    y2 - 29 - impact * 23,
                    text="+1",
                    fill=GOLD,
                    font=(FONT.P, 18, "bold"),
                )

        if is_loser and impact > 0.35:
            canvas.create_text(
                (x1 + x2) / 2,
                y2 - 27,
                text="TERLAMBAT",
                fill=MUTED,
                font=(FONT.P, 10, "bold"),
            )
        elif not winner:
            canvas.create_text(
                (x1 + x2) / 2,
                y2 - 27,
                text="SIAP BEREBUT",
                fill=MUTED,
                font=(FONT.P, 9, "bold"),
            )

    def _draw_point_trail(
        self,
        winner: int,
        progress: float,
        center_x: float,
        center_y: float,
        board_size: float,
        panel_top: float,
        left_box: tuple[float, float, float, float],
        right_box: tuple[float, float, float, float],
    ) -> None:
        canvas = self.canvas
        target_box = left_box if winner == 1 else right_box
        start_x = center_x - board_size / 2 if winner == 1 else center_x + board_size / 2
        end_x = (target_box[0] + target_box[2]) / 2
        start_y = center_y
        end_y = panel_top + 47
        travel = max(0.0, min(1.0, (progress - 0.12) / 0.64))
        eased = 1 - (1 - travel) ** 3
        control_x = (start_x + end_x) / 2
        control_y = min(start_y, end_y) - 90

        def point_at(amount: float) -> tuple[float, float]:
            inverse = 1 - amount
            return (
                inverse * inverse * start_x
                + 2 * inverse * amount * control_x
                + amount * amount * end_x,
                inverse * inverse * start_y
                + 2 * inverse * amount * control_y
                + amount * amount * end_y,
            )

        trail_from = max(0.0, eased - 0.2)
        trail = [
            point_at(trail_from + (eased - trail_from) * index / 8)
            for index in range(9)
        ]
        canvas.create_line(
            *[coordinate for point in trail for coordinate in point],
            fill=GOLD,
            width=4,
            capstyle=tk.ROUND,
            smooth=True,
        )
        current_x, current_y = point_at(eased)
        radius = 8 + math.sin(progress * 36) ** 2 * 5
        for ghost_index in range(3, 0, -1):
            ghost_x, ghost_y = point_at(max(0.0, eased - ghost_index * 0.035))
            ghost_radius = radius * (1 - ghost_index * 0.18)
            canvas.create_oval(
                ghost_x - ghost_radius,
                ghost_y - ghost_radius,
                ghost_x + ghost_radius,
                ghost_y + ghost_radius,
                fill=CLR.GOLD_DARK,
                outline="",
            )
        canvas.create_oval(
            current_x - radius,
            current_y - radius,
            current_x + radius,
            current_y + radius,
            fill=GOLD,
            outline=TEXT,
            width=2,
        )
        if travel > 0.4:
            canvas.create_text(
                current_x,
                current_y - 23,
                text="+1",
                fill=GOLD,
                font=(FONT.P, 12, "bold"),
            )

    def start_animation(self, winner: int) -> None:
        if self._animation is not None:
            return

        self._animation = {
            "winner": winner,
            "started": time.perf_counter(),
            "duration": 2.25,
        }
        self._awarded = False
        self.status.configure(
            text=f"Pemain {winner} lebih cepat menekan! Poin sedang direbut...",
            text_color=GOLD,
        )
        self._set_controls_enabled(False)
        self._tick_animation()

    def _tick_animation(self) -> None:
        if self._animation is None:
            return
        elapsed = time.perf_counter() - float(self._animation["started"])
        duration = float(self._animation["duration"])
        progress = min(elapsed / duration, 1.0)

        if progress >= 0.78 and not self._awarded:
            winner = int(self._animation["winner"])
            self.scores[winner] += 1
            self._awarded = True
            self.status.configure(
                text=f"POIN PEMAIN {winner}! Lawan terlambat merebut pola.",
                text_color=GOLD,
            )

        self._draw_scene(progress)
        if progress < 1:
            self._animation_job = self.after(30, self._tick_animation)
            return

        self._animation = None
        self._animation_job = None
        self._set_controls_enabled(True)
        self._draw_scene()

    def _set_controls_enabled(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        self.p1_button.configure(state=state)
        self.p2_button.configure(state=state)
        self.reset_button.configure(state=state)

    def reset_scores(self) -> None:
        if self._animation is not None:
            return
        self.scores = {1: 3, 2: 3}
        self.status.configure(
            text="Skor direset. Pilih pemenang untuk melihat animasi.",
            text_color=MUTED,
        )
        self._draw_scene()


if __name__ == "__main__":
    PointStealDemo().mainloop()
