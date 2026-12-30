"""
ui/game_multiplayer.py — Multiplayer, Arcade, Tug-of-War, and WebSocket mixin for GameScreen.
"""

from __future__ import annotations

import queue
import threading
import time
import tkinter as tk

import customtkinter
from PIL import Image, ImageTk

from api.client import fire_async
from config import BASE_DIR, DISPLAY_HALF, TUG_ANIMATION_MS, TUG_REQUIRED_FRAMES
from core.session_results import SessionQuestionRecord
from core.tug_state import (
    decode_tug_score,
    ease_tug_position,
    encode_tug_score,
    tug_marker_x,
)
from state import STATE
from ui.arcade_fx import ArcadeClashFX, ClashState
from ui.theme import CLR, FONT, RADIUS


_ARCADE_LOSER_DONE_SENTINEL_BASE = -1000


def _fire_event(event_type: str, level: int = 0, time_sec: float = 0.0):
    """Fire game event to API (async, best-effort)."""
    from config import API_SERVER_URL
    if not API_SERVER_URL or not STATE.is_multiplayer:
        return
    room = STATE.tournament_room_code if STATE.tournament_mode else STATE.current_room_code
    fire_async(
        f"{API_SERVER_URL}/api/game/event",
        {
            "type":        event_type,
            "room_id":     room,
            "player_name": STATE.nick_name,
            "player_num":  STATE.player_num,
            "level":       level,
            "time_sec":    round(float(time_sec), 3),
        },
        fallback_filename=None,
    )
    # Also broadcast via WS
    ws = STATE.ws_client
    if ws and ws.connected:
        if event_type == "level_start":
            ws.send({"type": "level_start", "player_id": f"P{STATE.player_num}",
                     "player_name": STATE.nick_name, "player_num": STATE.player_num,
                     "level": level})
        elif event_type == "level_complete":
            ws.send({"type": "score_update", "player_id": f"P{STATE.player_num}",
                     "player_name": STATE.nick_name, "player_num": STATE.player_num,
                     "game_score": level, "blocks_hit": int(time_sec)})


def tug_player_labels(
    nick_name: str,
    player_num: int,
    is_competition: bool,
) -> tuple[str, str]:
    if not is_competition:
        return nick_name, ""
    left_name = nick_name if player_num == 2 else "Pemain 2"
    right_name = nick_name if player_num == 1 else "Pemain 1"
    return left_name, right_name


class GameMultiplayerMixin:
    """Mixin providing Tug-of-War, Arcade mode, WebSocket sync, and heartbeat for GameScreen."""

    # ── Tug-of-War UI & animation ─────────────────────────────────────────────

    def _build_tug_panel(self, parent):
        if getattr(self, "_is_training_mode", False):
            self._tug_card = None
            self._tug_canvas = None
            self._tug_label = None
            return
        tug_card = customtkinter.CTkFrame(
            parent, fg_color=CLR.CARD, corner_radius=RADIUS.DEFAULT,
            border_width=1, border_color=CLR.SUBTLE_BORDER,
        )
        self._tug_card = tug_card
        tug_card.grid(
            row=1,
            column=0,
            columnspan=2,
            sticky="ew",
            padx=10 if DISPLAY_HALF else 20,
            pady=(0, 10),
        )
        tug_card.grid_columnconfigure(0, weight=1)

        if self._arcade_mode:
            customtkinter.CTkLabel(
                tug_card, text="SKOR PERTANDINGAN",
                font=(FONT.P, 11, "bold"), text_color=CLR.MUTED,
            ).grid(row=0, column=0, pady=(8, 2))
            self._arcade_score_lbl = customtkinter.CTkLabel(
                tug_card, text="P1  0     —     0  P2",
                font=(FONT.P, 26, "bold"), text_color=CLR.GOLD,
            )
            self._arcade_score_lbl.grid(row=1, column=0, pady=(2, 0))
            self._arcade_round_lbl = customtkinter.CTkLabel(
                tug_card, text="Pola yang sama untuk kedua pemain",
                font=(FONT.P, 10), text_color=CLR.MUTED,
            )
            self._arcade_round_lbl.grid(row=2, column=0, pady=(0, 8))
            tug_card.grid_remove()
            return

        customtkinter.CTkLabel(
            tug_card, text="TARIK TAMBANG",
            font=(FONT.P, 11, "bold"), text_color=CLR.MUTED,
        ).grid(row=0, column=0, pady=(8, 2))

        self._tug_canvas = tk.Canvas(
            tug_card, height=84, background=CLR.CARD,
            highlightthickness=0,
        )
        self._tug_canvas.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 8))
        self._tug_canvas.bind("<Configure>", lambda _event: self._draw_tug())

        self._tug_label = customtkinter.CTkLabel(
            tug_card, text="Posisi tengah",
            font=(FONT.P, 10), text_color=CLR.MUTED,
        )
        self._tug_label.grid(row=2, column=0, pady=(0, 8))
        tug_card.grid_remove()
        self.after_idle(self._draw_tug)

    def _show_tug_panel(self):
        if getattr(self, "_tug_card", None) is None:
            return
        self._tug_card.grid()
        if self._arcade_mode:
            self._refresh_arcade_score()
            return
        self.after_idle(self._draw_tug)

    def _hide_tug_panel(self):
        if getattr(self, "_tug_card", None) is not None:
            self._tug_card.grid_remove()

    def _draw_tug(self):
        if self._arcade_mode or getattr(self, "_is_training_mode", False):
            return
        canvas = self._tug_canvas
        if canvas is None:
            return

        canvas.update_idletasks()
        width = max(canvas.winfo_width(), 240)
        height = max(canvas.winfo_height(), 70)
        left = 28
        right = width - 28
        center_y = height // 2

        canvas.delete("all")
        canvas.create_line(left, center_y, right, center_y,
                           fill=CLR.SUBTLE_BORDER, width=10)
        canvas.create_line(left, center_y, right, center_y,
                           fill=CLR.FROST, width=3)

        canvas.create_rectangle(left - 8, center_y - 18, left + 8, center_y + 18,
                                fill=CLR.ACCENT2, outline="")
        canvas.create_rectangle(right - 8, center_y - 18, right + 8, center_y + 18,
                                fill=CLR.ACCENT, outline="")

        marker_x = tug_marker_x(
            self._tug_visual_position,
            left,
            right,
            max_position=self._tug_state.max_position,
        )
        canvas.create_line(marker_x, center_y - 24, marker_x, center_y + 24,
                           fill=CLR.GOLD, width=2)
        marker_asset = self._get_tug_marker_asset()
        if marker_asset is not None:
            self._tug_marker_photo = ImageTk.PhotoImage(marker_asset)
            canvas.create_image(
                marker_x,
                center_y,
                image=self._tug_marker_photo,
                anchor="center",
            )
        else:
            canvas.create_oval(marker_x - 12, center_y - 12,
                               marker_x + 12, center_y + 12,
                               fill=CLR.GOLD, outline=CLR.BG, width=3)

        left_name, right_name = tug_player_labels(
            nick_name=STATE.nick_name,
            player_num=STATE.player_num,
            is_competition=STATE.is_multiplayer or STATE.tournament_mode,
        )
        canvas.create_text(left, 12, text=left_name, fill=CLR.MUTED,
                           font=(FONT.P, 9, "bold"), anchor="n")
        if right_name:
            canvas.create_text(right, 12, text=right_name, fill=CLR.MUTED,
                               font=(FONT.P, 9, "bold"), anchor="n")

    def _get_tug_marker_asset(self):
        if self._tug_marker_asset_cache is not None:
            return self._tug_marker_asset_cache
        try:
            image = Image.open(
                BASE_DIR / "FILES" / "TEST_100x100" / "01.jpg"
            ).convert("RGB")
            self._tug_marker_asset_cache = image.resize(
                (52, 52),
                Image.Resampling.LANCZOS,
            )
            return self._tug_marker_asset_cache
        except Exception:
            return None

    def _animate_tug_to(self, old_position: float, new_position: float):
        if self._tug_anim_job:
            self.after_cancel(self._tug_anim_job)
            self._tug_anim_job = None

        started = time.monotonic()
        duration = max(TUG_ANIMATION_MS / 1000.0, 0.05)

        def _tick():
            elapsed = time.monotonic() - started
            progress = min(elapsed / duration, 1.0)
            visual_position = ease_tug_position(
                old_position,
                new_position,
                progress,
            )
            self._tug_visual_position = visual_position
            self._draw_tug()
            if progress < 1:
                self._tug_anim_job = self.after(16, _tick)
            else:
                self._tug_visual_position = new_position
                self._tug_anim_job = None
                self._draw_tug()

        _tick()

    def _apply_tug_pull(self, player_num: int) -> bool:
        if getattr(self, "_is_training_mode", False) or self._tug_match_finished:
            return False
        result = self._tug_state.apply_pull(player_num)
        if not result.changed:
            return False

        self._tug_sequence += 1
        self._animate_tug_to(self._tug_visual_position, result.new_position)
        if self._tug_label:
            side = "kanan" if player_num == 1 else "kiri"
            self._tug_label.configure(
                text=f"Pemain {player_num} menarik ke {side}"
            )

        ws = STATE.ws_client
        if STATE.is_multiplayer and ws and ws.connected:
            ws.send({
                "type": "tug_pull",
                "player_id": f"P{player_num}",
                "player_name": STATE.nick_name,
                "player_num": player_num,
                "position": round(result.new_position, 4),
                "sequence": self._tug_sequence,
            })
            ws.send({
                "type": "score_update",
                "player_id": f"P{player_num}",
                "player_name": STATE.nick_name,
                "player_num": player_num,
                "game_score": self.current_question,
                "blocks_hit": encode_tug_score(result.new_position),
                "tug_position": round(result.new_position, 4),
                "tug_sequence": self._tug_sequence,
            })

        if result.winner is not None:
            self._tug_match_finished = True
            self._show_celebration(
                f"PEMAIN {result.winner} MENANG!",
                duration=1800,
            )
        return True

    def _reset_tug_state(self):
        if self._tug_anim_job:
            self.after_cancel(self._tug_anim_job)
            self._tug_anim_job = None
        self._tug_state.reset()
        self._tug_visual_position = 0.0
        self._tug_answer_streak = 0
        self._tug_confirmed_design = None
        self._tug_cooldown_until = 0.0
        self._tug_sequence = 0
        self._tug_remote_sequences = {}
        self._tug_match_finished = False
        self._draw_tug()

    # ── Arcade mode & FX ──────────────────────────────────────────────────────

    def _refresh_arcade_score(self):
        if not self._arcade_mode:
            return
        p1, p2 = self._arcade_scores[1], self._arcade_scores[2]
        if hasattr(self, "_arcade_score_lbl"):
            self._arcade_score_lbl.configure(text=f"P1  {p1}     —     {p2}  P2")
        if hasattr(self, "_arcade_round_lbl"):
            if self.current_question >= 9:
                text = "TIE-BREAK x2 • NILAI 2 POIN"
            else:
                text = f"SOAL {self.current_question}/8 • NILAI 1 POIN"
            self._arcade_round_lbl.configure(text=text)

    def _check_arcade_answer(self, sorted_design: list):
        finishing_after_loss = getattr(self, "_arcade_finishing_after_loss", False)
        if self._arcade_answer_lock:
            return
        if not finishing_after_loss and not self._task_flags.get(self.current_question, False):
            return
        expected = self._patterns_by_id[self.current_variant].detection_design
        if tuple(sorted_design) != expected:
            self._arcade_answer_streak = 0
            return
        self._arcade_answer_streak += 1
        if self._arcade_answer_streak >= TUG_REQUIRED_FRAMES:
            if finishing_after_loss:
                self._complete_arcade_after_loss(skipped=False)
            else:
                self._submit_arcade_answer()

    def _submit_arcade_answer(self):
        if self._arcade_answer_lock or not self.timer_running:
            return
        ws = STATE.ws_client
        if not (ws and ws.connected):
            if hasattr(self, "_arcade_round_lbl"):
                self._arcade_round_lbl.configure(
                    text="Koneksi pertandingan terputus — jawaban belum terkirim",
                )
            print(">>> [ARCADE] Answer not sent: WebSocket disconnected")
            return
        self._arcade_answer_lock = True
        self._arcade_answer_sent = True
        self._arcade_answer_streak = 0
        elapsed = max(0.0, time.time() - self.start_task)
        self._arcade_submitted_elapsed = round(elapsed, 2)
        message = {
            "type": "arcade_answer",
            "player_id": f"P{STATE.player_num}",
            "player_num": STATE.player_num,
            "round": self.current_question,
            "elapsed": round(elapsed, 3),
        }
        ws.send(message)
        print(
            f">>> [ARCADE] Correct answer submitted: P{STATE.player_num}, "
            f"round={self.current_question}, ws_connected={bool(ws and ws.connected)}"
        )
        if hasattr(self, "_arcade_round_lbl"):
            self._arcade_round_lbl.configure(
                text="Jawaban benar — menunggu keputusan server…",
            )
        # Do not resolve a competition rally locally: both clients must
        # receive the same authoritative result from the room server.

    @staticmethod
    def _arcade_winner_num(result: dict) -> int:
        """Accept the numeric winner field or legacy P1/P2 server labels."""
        winner = result.get("winner_num", result.get("winner", 0))
        if isinstance(winner, str):
            winner = winner.strip().upper().removeprefix("P")
        try:
            return int(winner)
        except (TypeError, ValueError):
            return 0

    def _apply_arcade_round_result(self, result: dict):
        round_num = int(result.get("round", 0))
        winner = self._arcade_winner_num(result)
        if round_num != self.current_question or round_num <= self._arcade_result_round:
            return
        if winner not in (1, 2):
            return

        scores_before = dict(self._arcade_scores)
        history_before = list(self._arcade_history)
        self._arcade_result_round = round_num
        self._arcade_answer_lock = True
        self._arcade_scores[1] = int(result.get("p1_score", self._arcade_scores[1]))
        self._arcade_scores[2] = int(result.get("p2_score", self._arcade_scores[2]))
        self._arcade_history.append(winner)
        point_value = int(result.get("point_value", 1))
        match_finished = result.get("match_finished")
        if match_finished is None:
            match_finished = (
                (round_num == 8 and self._arcade_scores[1] != self._arcade_scores[2])
                or round_num >= 9
            )
        self._arcade_match_finished = bool(match_finished)
        if not self._arcade_match_finished and round_num == 8:
            self._enable_arcade_tiebreak_round()

        is_local_winner = (winner == STATE.player_num)
        record = self._question_results[round_num - 1]
        if is_local_winner:
            submitted = getattr(self, "_arcade_submitted_elapsed", None)
            elapsed = (
                submitted
                if submitted is not None
                else round(max(0.0, time.time() - self.start_task), 2)
            )
            self._arcade_submitted_elapsed = None
            self.timer_task_all.append(elapsed)
            self.variant_played_list.append(self.current_variant)
            record.mark_completed(elapsed)
            self._task_flags[round_num] = False
        else:
            self._arcade_submitted_elapsed = None
            self._arcade_paused_elapsed = max(0.0, time.time() - self.start_task)

        if round_num <= len(self._badges):
            self._update_badge(
                round_num,
                state="completed" if is_local_winner else "lost",
            )
        self._reset_timer()
        self._show_arcade_point_animation(
            winner,
            point_value,
            round_num,
            scores_before=scores_before,
            history_before=history_before,
        )

    def _enable_arcade_tiebreak_round(self) -> None:
        if len(self._session_patterns) >= 9 or self._arcade_tiebreak_pattern is None:
            return
        tiebreak = self._arcade_tiebreak_pattern
        self._session_patterns.append(tiebreak)
        self._patterns_by_id[tiebreak.pattern_id] = tiebreak
        self._question_results.append(SessionQuestionRecord(tiebreak))
        self._task_flags[9] = True

    def _arcade_player_names(self) -> dict[int, str] | None:
        names: dict[int, str] = {}
        if STATE.player_num in (1, 2) and getattr(STATE, "nick_name", ""):
            names[STATE.player_num] = STATE.nick_name
            opp_num = 3 - STATE.player_num
            if self._opp_name:
                names[opp_num] = self._opp_name
        return names or None

    def _cancel_arcade_fx(self) -> None:
        if self._arcade_fx is not None:
            self._arcade_fx.cancel()
            self._arcade_fx = None

    def _on_arcade_fx_event(self, event_name: str, state: ClashState) -> None:
        if self._arcade_audio is not None:
            self._arcade_audio.play_event(event_name, state)
        if event_name.startswith("token"):
            self._refresh_arcade_score()

    def _show_arcade_point_animation(
        self,
        winner: int,
        point_value: int,
        round_num: int,
        *,
        scores_before: dict[int, int] | None = None,
        history_before: list[int] | None = None,
    ):
        self._cancel_arcade_fx()
        canvas = self._arcade_overlay_canvas
        canvas.place(relx=0, rely=0, relwidth=1, relheight=1)
        canvas.tk.call("raise", canvas._w)
        canvas.update_idletasks()

        if scores_before is None:
            scores_before = dict(self._arcade_scores)
            if winner in (1, 2):
                scores_before[winner] = max(0, scores_before[winner] - point_value)

        state = ClashState(
            winner=winner,
            point_value=point_value,
            scores_before=scores_before,
            scores_after=dict(self._arcade_scores),
            local_player=STATE.player_num,
            round_num=round_num,
            total_rounds=len(self._session_patterns),
            history=list(history_before or []),
            player_names=self._arcade_player_names(),
            match_finished=self._arcade_match_finished,
        )
        self._arcade_last_clash_state = state
        self._arcade_fx = ArcadeClashFX(
            canvas,
            state,
            on_event=lambda name: self._on_arcade_fx_event(name, state),
            mode="point_only",
        )
        self._arcade_fx.play(on_done=lambda: self._on_arcade_fx_done(round_num, winner))

    def _on_arcade_fx_done(self, resolved_round: int, winner: int):
        self._cancel_arcade_fx()
        self._arcade_overlay_job = None
        if self._arcade_overlay_canvas is not None:
            self._arcade_overlay_canvas.place_forget()

        if winner == STATE.player_num:
            if resolved_round in getattr(self, "_arcade_loser_done_rounds", set()):
                self._start_arcade_next_round_countdown(resolved_round)
            else:
                self._show_arcade_waiting_overlay(resolved_round)
        else:
            self._enter_arcade_finishing_after_loss(resolved_round)

    def _start_arcade_next_round_countdown(self, resolved_round: int):
        self._hide_arcade_waiting_overlay()
        skip_btn = getattr(self, "_arcade_skip_btn", None)
        if skip_btn is not None:
            skip_btn.place_forget()
        self._cancel_arcade_fx()

        state = getattr(self, "_arcade_last_clash_state", None)
        canvas = self._arcade_overlay_canvas
        if state is None or canvas is None:
            self._advance_arcade_round(resolved_round)
            return

        canvas.place(relx=0, rely=0, relwidth=1, relheight=1)
        canvas.tk.call("raise", canvas._w)
        canvas.update_idletasks()
        self._arcade_fx = ArcadeClashFX(
            canvas,
            state,
            on_event=lambda name: self._on_arcade_fx_event(name, state),
            mode="countdown_only",
        )
        self._arcade_fx.play(on_done=lambda: self._advance_arcade_round(resolved_round))

    def _show_arcade_waiting_overlay(self, round_num: int):
        self._arcade_waiting_opponent = True
        self._arcade_waiting_round = round_num
        self._arcade_answer_lock = True

        overlay = getattr(self, "_arcade_wait_overlay", None)
        if overlay is not None:
            overlay.place(relx=0, rely=0, relwidth=1, relheight=1)
            overlay.lift()
        force_btn = getattr(self, "_arcade_force_next_btn", None)
        if force_btn is not None:
            force_btn.pack_forget()
        if hasattr(self, "after"):
            if getattr(self, "_arcade_wait_fallback_job", None):
                try:
                    self.after_cancel(self._arcade_wait_fallback_job)
                except Exception:
                    pass
            self._arcade_wait_fallback_job = self.after(15000, self._show_arcade_force_next_btn)

    def _show_arcade_force_next_btn(self):
        self._arcade_wait_fallback_job = None
        if not getattr(self, "_arcade_waiting_opponent", False):
            return
        force_btn = getattr(self, "_arcade_force_next_btn", None)
        if force_btn is not None:
            force_btn.pack(pady=(0, 24))

    def _hide_arcade_waiting_overlay(self):
        job = getattr(self, "_arcade_wait_fallback_job", None)
        if job and hasattr(self, "after_cancel"):
            try:
                self.after_cancel(job)
            except Exception:
                pass
        self._arcade_wait_fallback_job = None
        self._arcade_waiting_opponent = False
        self._arcade_waiting_round = None
        force_btn = getattr(self, "_arcade_force_next_btn", None)
        if force_btn is not None:
            force_btn.pack_forget()
        overlay = getattr(self, "_arcade_wait_overlay", None)
        if overlay is not None:
            overlay.place_forget()

    def _force_advance_arcade_waiting(self):
        if getattr(self, "_arcade_waiting_opponent", False) and self._arcade_waiting_round is not None:
            round_num = self._arcade_waiting_round
            self._hide_arcade_waiting_overlay()
            self._start_arcade_next_round_countdown(round_num)

    def _enter_arcade_finishing_after_loss(self, round_num: int):
        self._arcade_finishing_after_loss = True
        self._arcade_answer_lock = False
        self._arcade_answer_streak = 0
        paused = max(0.0, float(getattr(self, "_arcade_paused_elapsed", 0.0)))
        self.start_task = time.time() - paused
        if hasattr(self, "_start_timer"):
            try:
                self._start_timer(start_offset=paused)
            except TypeError:
                self._start_timer()
        if hasattr(self, "_arcade_round_lbl"):
            self._arcade_round_lbl.configure(
                text="Poin direbut lawan — tetap selesaikan polamu (Enter untuk lewati)",
            )
        skip_btn = getattr(self, "_arcade_skip_btn", None)
        if skip_btn is not None:
            skip_btn.place(relx=1.0, rely=1.0, anchor="se", x=-20, y=-20)
            skip_btn.lift()
        if hasattr(self, "after_idle") and hasattr(self, "_render_pattern_image"):
            self.after_idle(self._render_pattern_image)

    def _complete_arcade_after_loss(self, skipped: bool = False):
        if not getattr(self, "_arcade_finishing_after_loss", False):
            return
        round_num = self.current_question
        self._arcade_finishing_after_loss = False
        self._arcade_answer_lock = True
        self._arcade_answer_streak = 0
        self._reset_timer()
        skip_btn = getattr(self, "_arcade_skip_btn", None)
        if skip_btn is not None:
            skip_btn.place_forget()

        if skipped:
            elapsed = 0.0
            self.timer_task_all.append(0.0)
            self.variant_played_list.append(self.current_variant)
            self._question_results[round_num - 1].mark_skipped()
        else:
            elapsed = round(max(0.0, time.time() - self.start_task), 2)
            self.timer_task_all.append(elapsed)
            self.variant_played_list.append(self.current_variant)
            self._question_results[round_num - 1].mark_lost(elapsed)

        self._task_flags[round_num] = False
        self._send_arcade_loser_done(round_num, elapsed, skipped=skipped)
        self._start_arcade_next_round_countdown(round_num)

    def _send_arcade_loser_done(self, round_num: int, elapsed: float, *, skipped: bool):
        ws = STATE.ws_client
        if not (ws and ws.connected):
            return
        ws.send({
            "type": "arcade_loser_done",
            "player_id": f"P{STATE.player_num}",
            "player_num": STATE.player_num,
            "round": round_num,
            "elapsed": round(float(elapsed), 3),
            "skipped": bool(skipped),
        })
        ws.send({
            "type": "score_update",
            "player_id": f"P{STATE.player_num}",
            "player_name": STATE.nick_name,
            "player_num": STATE.player_num,
            "game_score": round_num,
            "blocks_hit": _ARCADE_LOSER_DONE_SENTINEL_BASE - round_num,
            "arcade_loser_done_round": round_num,
        })

    def _on_arcade_loser_done_received(self, round_num: int):
        if round_num <= 0:
            return
        done_rounds = getattr(self, "_arcade_loser_done_rounds", None)
        if done_rounds is None:
            done_rounds = set()
            self._arcade_loser_done_rounds = done_rounds
        if round_num in done_rounds:
            return
        done_rounds.add(round_num)
        if (
            getattr(self, "_arcade_waiting_opponent", False)
            and getattr(self, "_arcade_waiting_round", None) == round_num
        ):
            self._hide_arcade_waiting_overlay()
            self._start_arcade_next_round_countdown(round_num)

    def _advance_arcade_round(self, resolved_round: int):
        self._cancel_arcade_fx()
        self._hide_arcade_waiting_overlay()
        self._arcade_overlay_job = None
        self._arcade_last_clash_state = None
        self._arcade_submitted_elapsed = None
        self._arcade_paused_elapsed = 0.0
        self._arcade_finishing_after_loss = False
        if self._arcade_match_finished or resolved_round >= len(self._session_patterns):
            p1, p2 = self._arcade_scores[1], self._arcade_scores[2]
            self._arcade_final_winner = 1 if p1 > p2 else 2 if p2 > p1 else 0
            self.end_test(skip_celebration=True)
            self._arcade_overlay_canvas.place_forget()
            return

        self.current_question = resolved_round + 1
        self._arcade_answer_sent = False
        self._arcade_answer_lock = False
        self._arcade_answer_streak = 0
        self._show_level_btn(self.current_question)
        self._refresh_arcade_score()
        self._load_level_pattern(self.current_question)
        self.start_task = time.time()
        _fire_event("level_start", level=self.current_question)
        self._reset_timer()
        self._start_timer()
        self._arcade_overlay_canvas.place_forget()
        # Repaint after the point overlay is removed so the next pattern is
        # visible even if the canvas configure event was swallowed meanwhile.
        self.after_idle(self._render_pattern_image)

    # ── Multiplayer / WS ──────────────────────────────────────────────────────

    def _setup_ws(self):
        ws = STATE.ws_client
        if ws:
            ws.on_message = self._on_ws_msg
            if ws.connected:
                return
            ws.close()
        from config import API_SERVER_URL
        room_code = STATE.tournament_room_code if STATE.tournament_mode else STATE.current_room_code
        if not API_SERVER_URL or not room_code:
            return
        from api.websocket_client import GameWebSocket
        STATE.ws_client = GameWebSocket(
            room_code=room_code,
            player_num=STATE.player_num,
            player_name=STATE.nick_name,
            on_message=self._on_ws_msg,
        )
        STATE.ws_client.connect()

    def _retry_send_ready(self, attempt: int = 0):
        ws = STATE.ws_client
        if ws and ws.connected:
            ws.send({"type": "player_ready", "player_id": f"P{STATE.player_num}",
                     "player_num": STATE.player_num})
            return
        if attempt >= 33:
            self.button_0.configure(text="MULAI TES", state="normal", fg_color=CLR.ACCENT)
            return
        self.after(300, lambda: self._retry_send_ready(attempt + 1))

    def _on_ws_msg(self, data: dict):
        # Called by websocket-client's background thread. Tk calls from this
        # thread can race window teardown and silently drop match results.
        if self._closing:
            return
        self._ws_message_q.put(data)

    def _schedule_ws_dispatch(self):
        if self._closing:
            return
        try:
            self._ws_dispatch_job = self.after(25, self._drain_ws_messages)
        except tk.TclError:
            self._ws_dispatch_job = None

    def _drain_ws_messages(self):
        self._ws_dispatch_job = None
        if self._closing:
            return
        while True:
            try:
                data = self._ws_message_q.get_nowait()
            except queue.Empty:
                break
            try:
                self._handle_ws(data)
            except Exception as exc:
                print(f">>> [WS] UI message handling failed: {exc}")
        self._schedule_ws_dispatch()

    def _handle_ws(self, data: dict):
        t = data.get("type", "")
        if t == "arcade_round_result":
            p1_score = data.get("p1_score", self._arcade_scores[1])
            p2_score = data.get("p2_score", self._arcade_scores[2])
            print(
                f">>> [ARCADE] Round result received: round={data.get('round')} "
                f"winner={data.get('winner_num', data.get('winner'))} "
                f"score={p1_score}-{p2_score}"
            )
        if t == "arcade_round_result" and self._arcade_mode:
            try:
                self._apply_arcade_round_result(data)
            except (TypeError, ValueError):
                return
        elif t == "arcade_loser_done" and self._arcade_mode and data.get("player_num") != STATE.player_num:
            try:
                round_num = int(data.get("round", 0))
            except (TypeError, ValueError):
                return
            self._on_arcade_loser_done_received(round_num)
        elif t == "tug_pull" and data.get("player_num") != STATE.player_num:
            sender = int(data.get("player_num", 0))
            sequence = int(data.get("sequence", 0))
            last_sequence = self._tug_remote_sequences.get(sender, 0)
            if sender not in (1, 2) or sequence <= last_sequence:
                return

            self._tug_remote_sequences[sender] = sequence
            try:
                position = float(data.get("position", self._tug_state.position))
            except (TypeError, ValueError):
                return

            try:
                result = self._tug_state.set_position(position)
            except ValueError:
                return
            if result.changed:
                self._animate_tug_to(
                    self._tug_visual_position,
                    result.new_position,
                )
                self._tug_label.configure(
                    text=f"Pemain {sender} menarik ke "
                         f"{'kanan' if sender == 1 else 'kiri'}"
                )
            if result.winner is not None:
                self._tug_match_finished = True
                self._show_celebration(
                    f"PEMAIN {result.winner} MENANG!",
                    duration=1800,
                )
        elif t == "score_update" and data.get("player_num") != STATE.player_num:
            if self._arcade_mode:
                done_round = data.get("arcade_loser_done_round")
                if done_round is None:
                    blocks_raw = data.get("blocks_hit")
                    try:
                        blocks_int = int(blocks_raw) if blocks_raw is not None else None
                    except (TypeError, ValueError):
                        blocks_int = None
                    if blocks_int is not None and blocks_int <= _ARCADE_LOSER_DONE_SENTINEL_BASE - 1:
                        done_round = _ARCADE_LOSER_DONE_SENTINEL_BASE - blocks_int
                if done_round is not None:
                    try:
                        self._on_arcade_loser_done_received(int(done_round))
                    except (TypeError, ValueError):
                        pass
                    return
            self._opp_level  = data.get("game_score", self._opp_level)
            self._opp_name   = data.get("player_name", self._opp_name or "Lawan")
            sender = int(data.get("player_num", 0))

            blocks_hit = data.get("blocks_hit")
            try:
                tug_position = decode_tug_score(int(blocks_hit)) if blocks_hit is not None else None
            except (TypeError, ValueError):
                tug_position = None
            if tug_position is not None:
                try:
                    result = self._tug_state.set_position(tug_position)
                except ValueError:
                    result = None
                if result is not None and result.changed:
                    self._animate_tug_to(
                        self._tug_visual_position,
                        result.new_position,
                    )
                    self._tug_label.configure(text=f"Pemain {sender} menarik")
                if result is not None and result.winner is not None:
                    self._tug_match_finished = True
                    self._show_celebration(
                        f"PEMAIN {result.winner} MENANG!",
                        duration=1800,
                    )
            else:
                self._opp_blocks = blocks_hit if blocks_hit is not None else self._opp_blocks
            self._refresh_opp_badge()
            tug_position = data.get("tug_position")
            tug_sequence = data.get("tug_sequence")
            if tug_position is not None and tug_sequence is not None:
                sender = int(data.get("player_num", 0))
                sequence = int(tug_sequence)
                last_sequence = self._tug_remote_sequences.get(sender, 0)
                if sender in (1, 2) and sequence > last_sequence:
                    self._tug_remote_sequences[sender] = sequence
                    try:
                        position = float(tug_position)
                        result = self._tug_state.set_position(position)
                    except (TypeError, ValueError):
                        result = None
                    if result is not None and result.changed:
                        self._animate_tug_to(
                            self._tug_visual_position,
                            result.new_position,
                        )
                        self._tug_label.configure(
                            text=f"Pemain {sender} menarik"
                        )
                    if result is not None and result.winner is not None:
                        self._tug_match_finished = True
                        self._show_celebration(
                            f"PEMAIN {result.winner} MENANG!",
                            duration=1800,
                        )
        elif t == "GAME_OVER" and data.get("player_num") != STATE.player_num:
            self._opp_finished = True
            self._refresh_opp_badge()
        elif t == "match_start":
            self._pending_match_start = True
            self._try_start_competition()
        elif t == "match_result":
            w, p1s, p2s = data.get("winner",""), data.get("p1_score",0), data.get("p2_score",0)
            if w:
                self._pending_match_result = (w, p1s, p2s)
                self.after(0, lambda: self._apply_match_result(w, p1s, p2s))

    def _try_start_competition(self):
        if not STATE.is_multiplayer or not self._pending_match_start:
            return
        if self._match_start_countdown_started:
            return
        if self._voice_preview_active:
            return
        self._pending_match_start = False
        self._match_start_countdown_started = True
        self.button_0.grid_remove()
        self._voice_preview_btn.grid_remove()
        self._show_tug_panel()
        self._refresh_arcade_score()
        self._show_level_btn(self.current_question)
        self._begin_match_countdown()

    def _refresh_opp_badge(self):
        if not STATE.is_multiplayer or not hasattr(self, "_opp_badge"):
            return
        lvl  = f"L{self._opp_level}" if self._opp_level > 0 else "--"
        name = self._opp_name or "Lawan"
        if self._opp_finished:
            self._opp_badge.configure(text=f"{name}: Selesai!", text_color=CLR.SUCCESS)
        else:
            t = f" ({self._opp_blocks} seconds)" if self._opp_blocks else ""
            self._opp_badge.configure(text=f"{name}: {lvl}{t}", text_color=CLR.ACCENT)

    # ── Heartbeat ─────────────────────────────────────────────────────────────

    def _start_heartbeat(self):
        if not STATE.is_multiplayer:
            return
        self._heartbeat_active = True
        from config import API_SERVER_URL
        if not API_SERVER_URL:
            return
        def _loop():
            while self._heartbeat_active:
                time.sleep(15)
                from api.client import post
                post(f"{API_SERVER_URL}/api/game/event", {
                    "type": "heartbeat",
                    "room_id": STATE.tournament_room_code if STATE.tournament_mode else STATE.current_room_code,
                    "player_name": STATE.nick_name, "player_num": STATE.player_num,
                }, timeout=5)
        threading.Thread(target=_loop, daemon=True).start()

    def _stop_heartbeat(self):
        self._heartbeat_active = False
