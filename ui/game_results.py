"""
ui/game_results.py — End-of-session submission, insights, and results dashboard mixin for GameScreen.
"""

from __future__ import annotations

import time

import customtkinter

from api.duel import poll_result as poll_duel_result, submit_result as submit_duel_result
from api.participants import save_session_locally, submit_results
from api.tournament import send_event as send_tournament_event
from config import MAX_LEVEL, RESULTS_DIR
from core.game_logic import compute_visuo_spatial, star_rating
from core.training_progress import build_training_summary, load_participant_training_history
from state import STATE
from ui.theme import CLR, FONT, RADIUS
from ui.training_fx import SessionTrendChart
from ui.widgets import PatternResultRow, StatCard


def build_session_insights(times: list[float]) -> dict[str, float | int]:
    """Build the descriptive metrics shared by the UI and local JSON payload."""
    valid_times = [time_sec for time_sec in times if time_sec > 0]
    fastest_level = slowest_level = 0
    fastest_time = slowest_time = 0.0
    if valid_times:
        fastest_time = min(valid_times)
        slowest_time = max(valid_times)
        fastest_level = times.index(fastest_time) + 1
        slowest_level = times.index(slowest_time) + 1

    return {
        "total_time": float(sum(times)),
        "average_time": float(sum(valid_times) / len(valid_times)) if valid_times else 0.0,
        "completed_levels": sum(time_sec > 0 for time_sec in times),
        "fastest_level": fastest_level,
        "fastest_time": fastest_time,
        "slowest_level": slowest_level,
        "slowest_time": slowest_time,
    }


class GameResultsMixin:
    """Mixin providing end-of-test submission and results dashboard UI for GameScreen."""

    # ── End test ──────────────────────────────────────────────────────────────

    def end_test(self, skip_celebration: bool = False):
        self._hide_tug_panel()
        self._stop_heartbeat()
        self._stop_threads()
        self._reset_timer()
        self.timer_running = False
        total_time = float(sum(self.timer_task_all))
        age_real   = int(STATE.age_range_code)
        is_duel    = STATE.current_mode == "competition" or STATE.tournament_mode

        if is_duel:
            age_cog      = 0
            visuo_spatial = 0
        else:
            age_cog = (
                int(sum(self.cognitive_age_list) / len(self.cognitive_age_list))
                if self.cognitive_age_list else 0
            )
            visuo_spatial = compute_visuo_spatial(age_real, age_cog)

        if skip_celebration:
            self._finish_test(total_time, age_real, age_cog, visuo_spatial)
            return
        if getattr(self, "_is_training_mode", False) and getattr(self, "_celebration_overlay", None) is not None:
            _, star_lbl = star_rating(total_time)
            self._celebration_overlay.play(
                title="LATIHAN SELESAI!",
                subtitle=star_lbl,
                audio=getattr(self, "_arcade_audio", None),
                on_done=lambda: self._finish_test(
                    total_time, age_real, age_cog, visuo_spatial,
                ),
            )
            return
        self._show_celebration("TES SELESAI!", duration=2500)
        self.after(2500, lambda: self._finish_test(
            total_time, age_real, age_cog, visuo_spatial,
        ))

    def _finish_test(self, total_time, age_real, age_cog, visuo_spatial):
        uid    = STATE.current_participant_uid
        times  = self.timer_task_all
        insights = build_session_insights(times)
        client_ts = int(time.time())

        payload = {
            "uid":           uid,
            "mode":          "tournament" if STATE.tournament_mode else STATE.current_mode,
            "nick_name":     STATE.nick_name,
            "gender":        STATE.gender_code,
            "age":           age_real,
            **{f"task{i+1:02d}": float(times[i]) if i < len(times) else 0.0
               for i in range(8)},
            **(
                {"task09": float(times[8])}
                if len(times) >= 9 else {}
            ),
            "task_avg":      insights["average_time"],
            "session_insights": insights,
            "cognitive_age": age_cog,
            "visuo_spatial": visuo_spatial,
            "cog_age_list":  list(self.cognitive_age_list),
            "variant_list":  self.variant_played_list,
            "question_results": [
                record.to_payload() for record in self._question_results
            ],
            "client_ts":     client_ts,
        }
        if self._arcade_mode:
            payload.update({
                "arcade_score": self._arcade_scores[STATE.player_num],
                "arcade_opponent_score": self._arcade_scores[3 - STATE.player_num],
                "arcade_winner": self._arcade_final_winner,
            })

        save_session_locally(payload)
        result_thread = None
        if uid:
            result_thread = submit_results(uid, payload)
            self._results_save_message = "Data sesi dikirim ke web & tersimpan lokal"
        else:
            self._results_save_message = "Data sesi tersimpan lokal"

        score = (
            float(self._arcade_scores[STATE.player_num])
            if self._arcade_mode else float(sum(times))
        )

        if STATE.tournament_mode and STATE.tournament_room_code:
            p_num = 1 if STATE.tournament_is_p1 else 2
            send_tournament_event(
                STATE.tournament_room_code, "match_finished",
                player_num=p_num, score=score,
            )

        if (STATE.is_multiplayer and not STATE.tournament_mode
                and STATE.current_room_code and uid):
            if result_thread:
                result_thread.join(timeout=15)
            submit_duel_result(STATE.current_room_code, uid, STATE.player_num, score)

        ws = STATE.ws_client
        if STATE.is_multiplayer and ws and ws.connected:
            ws.send({
                "type":        "GAME_OVER",
                "player_id":   f"P{STATE.player_num}",
                "player_name": STATE.nick_name,
                "player_num":  STATE.player_num,
                "game_score": (
                    self._arcade_scores[STATE.player_num]
                    if self._arcade_mode
                    else sum(1 for t in times if t > 0)
                ),
            })

        self._build_results_dashboard(
            age_real, total_time, age_cog, visuo_spatial, client_ts=client_ts,
        )

    # ── Results dashboard ─────────────────────────────────────────────────────

    def _ensure_results_action_bar(self, total_time: float):
        if not self._action_bar_built:
            self._results_bar.grid_columnconfigure((0, 1, 2), weight=1)
            customtkinter.CTkButton(
                self._results_bar, text="Main Lagi",
                font=(FONT.P, 14, "bold"),
                fg_color=CLR.ACCENT, hover_color=CLR.ACCENT2,
                text_color=CLR.TEXT, corner_radius=RADIUS.DEFAULT, height=52,
                command=self._retry,
            ).grid(row=0, column=0, padx=(16, 4), pady=10, sticky="ew")
            customtkinter.CTkButton(
                self._results_bar, text="Salin Hasil",
                font=(FONT.P, 14, "bold"),
                fg_color=CLR.CARD, hover_color=CLR.SUBTLE_BORDER,
                text_color=CLR.TEXT, corner_radius=RADIUS.DEFAULT, height=52,
                command=lambda: self._copy_results(total_time),
            ).grid(row=0, column=1, padx=4, pady=10, sticky="ew")
            customtkinter.CTkButton(
                self._results_bar, text="✕ Kembali ke Beranda",
                font=(FONT.P, 14, "bold"),
                fg_color=CLR.DANGER, hover_color=CLR.DANGER_HOVER,
                text_color=CLR.TEXT, corner_radius=RADIUS.DEFAULT, height=52,
                command=self._switch_player,
            ).grid(row=0, column=2, padx=(4, 16), pady=10, sticky="ew")
            self._action_bar_built = True

        self._results_bar.grid()

    def _animate_count_up(self, label: customtkinter.CTkLabel, target_value: float, duration_ms: int = 600):
        start_ts = time.perf_counter()
        duration_s = max(0.1, duration_ms / 1000.0)

        def _tick():
            if not label.winfo_exists():
                return
            progress = min((time.perf_counter() - start_ts) / duration_s, 1.0)
            eased = 1.0 - (1.0 - progress) ** 3
            label.configure(text=f"{target_value * eased:.1f} seconds")
            if progress < 1.0:
                self.after(16, _tick)

        label.configure(text="0.0 seconds")
        self.after(16, _tick)

    def _build_training_results_dashboard(self, total_time: float, client_ts: int | None = None):
        self._duel_result_lbl = None
        self._winlose_lbl = None

        self._content.grid_remove()
        self._training_results_frame.grid()
        self._exit_btn.place(relx=1.0, rely=0.0, anchor="ne", x=-12, y=8)
        self._exit_btn.lift()

        for widget in self._training_results_frame.winfo_children():
            widget.destroy()

        ts_now = client_ts or int(time.time())
        history = load_participant_training_history(
            RESULTS_DIR,
            STATE.current_participant_uid,
            STATE.nick_name,
            exclude_timestamp=ts_now,
        )
        summary = build_training_summary(
            self.timer_task_all,
            getattr(self, "_training_max_combo", 0),
            history,
            current_ts=ts_now,
        )

        self._training_results_frame.grid_columnconfigure((0, 2), weight=1)
        self._training_results_frame.grid_columnconfigure(1, weight=3, minsize=720)

        container = customtkinter.CTkFrame(self._training_results_frame, fg_color="transparent")
        container.grid(row=0, column=1, sticky="nsew", padx=24, pady=(16, 28))
        container.grid_columnconfigure(0, weight=1)

        # Header
        save_msg = getattr(self, "_results_save_message", "")
        customtkinter.CTkLabel(
            container,
            text="LATIHAN SELESAI",
            font=(FONT.P, 28, "bold"),
            text_color=CLR.TEXT,
        ).grid(row=0, column=0, pady=(4, 2))
        if save_msg:
            customtkinter.CTkLabel(
                container,
                text=save_msg,
                font=(FONT.P, 12),
                text_color=CLR.MUTED,
            ).grid(row=1, column=0, pady=(0, 12))

        # Hero Accomplishment Card
        hero = customtkinter.CTkFrame(
            container,
            fg_color=CLR.CARD,
            corner_radius=RADIUS.DEFAULT,
            border_width=1,
            border_color=CLR.GOLD if summary.is_personal_best else CLR.BORDER,
        )
        hero.grid(row=2, column=0, sticky="ew", pady=(0, 14))
        hero.grid_columnconfigure(0, weight=1)

        if summary.is_personal_best:
            banner_txt = "🏆 REKOR PRIBADI BARU!"
            banner_fg = CLR.GOLD
            banner_bg = CLR.SUBTLE_BG
        elif summary.is_first_session:
            banner_txt = "🌱 SESI PERTAMA SELESAI!"
            banner_fg = CLR.ACCENT2
            banner_bg = CLR.SUBTLE_BG
        elif summary.delta_vs_previous is not None and summary.delta_vs_previous < -0.05:
            banner_txt = f"⚡ {abs(summary.delta_vs_previous):.1f} dtk/pola lebih cepat dari sesi lalu!"
            banner_fg = CLR.SUCCESS
            banner_bg = CLR.SUCCESS_BG
        else:
            banner_txt = f"💪 Sesi ke-{summary.total_sessions} tuntas!"
            banner_fg = CLR.ACCENT2
            banner_bg = CLR.SUBTLE_BG

        customtkinter.CTkLabel(
            hero,
            text=banner_txt,
            font=(FONT.P, 13, "bold"),
            text_color=banner_fg,
            fg_color=banner_bg,
            corner_radius=RADIUS.PILL,
            padx=16,
            pady=6,
        ).grid(row=0, column=0, pady=(18, 8))

        stars, star_lbl = star_rating(total_time)
        customtkinter.CTkLabel(
            hero, text=stars, font=(FONT.P, 28), text_color=CLR.GOLD,
        ).grid(row=1, column=0, pady=(0, 2))

        total_lbl = customtkinter.CTkLabel(
            hero, text=f"{total_time:.1f} seconds", font=(FONT.P, 50, "bold"), text_color=CLR.GOLD,
        )
        total_lbl.grid(row=2, column=0, pady=(0, 2))
        self._animate_count_up(total_lbl, total_time)

        customtkinter.CTkLabel(
            hero, text=star_lbl, font=(FONT.P, 20, "bold"), text_color=CLR.SUCCESS,
        ).grid(row=3, column=0, pady=(0, 2))
        customtkinter.CTkLabel(
            hero, text="Total Waktu", font=(FONT.P, 12), text_color=CLR.MUTED,
        ).grid(row=4, column=0, pady=(0, 12))

        if summary.badges:
            badge_row = customtkinter.CTkFrame(hero, fg_color="transparent")
            badge_row.grid(row=5, column=0, pady=(0, 18))
            color_map = {
                "gold": (CLR.GOLD, CLR.SUBTLE_BG),
                "success": (CLR.SUCCESS, CLR.SUCCESS_BG),
                "accent": (CLR.ACCENT2, CLR.SUBTLE_BG),
            }
            for badge in summary.badges:
                fg_c, bg_c = color_map.get(badge.color_key, (CLR.TEXT, CLR.SUBTLE_BG))
                customtkinter.CTkLabel(
                    badge_row,
                    text=f"{badge.icon} {badge.title}",
                    font=(FONT.P, 12, "bold"),
                    text_color=fg_c,
                    fg_color=bg_c,
                    corner_radius=RADIUS.PILL,
                    padx=14,
                    pady=6,
                ).pack(side="left", padx=5)

        # 4 StatCards
        stats = customtkinter.CTkFrame(container, fg_color="transparent")
        stats.grid(row=3, column=0, sticky="ew", pady=(0, 14))
        stats.grid_columnconfigure((0, 1, 2, 3), weight=1)
        insights = build_session_insights(self.timer_task_all)
        average_time = insights["average_time"]
        fastest_level = insights["fastest_level"]
        fastest_time = insights["fastest_time"]
        slowest_level = insights["slowest_level"]
        slowest_time = insights["slowest_time"]
        cards = (
            ("Rata-rata/Level", f"{average_time:.1f} seconds"),
            ("Tercepat", f"L{fastest_level} · {fastest_time:.1f}s" if fastest_level else "-"),
            ("Terlama", f"L{slowest_level} · {slowest_time:.1f}s" if slowest_level else "-"),
            ("Rentang Waktu", f"{fastest_time:.1f}-{slowest_time:.1f}s" if fastest_level else "-"),
        )
        for column, (title, value) in enumerate(cards):
            StatCard(stats, title, value).grid(row=0, column=column, padx=4, sticky="ew")

        # Cross-session trend chart
        SessionTrendChart(container, summary).grid(row=4, column=0, sticky="ew", pady=(0, 16))

        # Per-question patterns and times
        attempted_questions = [
            record for record in self._question_results
            if record.status != "not_started"
        ]
        if attempted_questions:
            customtkinter.CTkLabel(
                container, text="Soal pada Sesi Ini",
                font=(FONT.P, 15, "bold"), text_color=CLR.TEXT,
            ).grid(row=5, column=0, pady=(4, 8), sticky="w")
            for index, record in enumerate(attempted_questions):
                PatternResultRow(
                    container,
                    record.pattern,
                    record.status,
                    record.time_seconds,
                ).grid(row=6 + index, column=0, sticky="ew", pady=4)

        self._ensure_results_action_bar(total_time)

    def _build_results_dashboard(self, age_real, total_time, age_cog, visuo_spatial, client_ts=None):
        if getattr(self, "_is_training_mode", False) and getattr(self, "_training_results_frame", None) is not None:
            self._build_training_results_dashboard(total_time, client_ts=client_ts)
            return

        self._duel_result_lbl  = None
        self._winlose_lbl      = None

        self._design_frame.grid_remove()
        self._results_frame.grid()
        self._exit_btn.place(relx=1.0, rely=0.0, anchor="ne", x=-12, y=8)

        for w in self._results_frame.winfo_children():
            w.destroy()

        # Header
        customtkinter.CTkLabel(
            self._results_frame,
            text=f"TES SELESAI\n{getattr(self, '_results_save_message', '')}",
            font=(FONT.P, 26, "bold"), text_color=CLR.TEXT,
        ).grid(row=0, column=0, pady=(20, 6))

        customtkinter.CTkFrame(
            self._results_frame, fg_color=CLR.ACCENT, height=3, corner_radius=0,
        ).grid(row=1, column=0, sticky="ew", padx=20, pady=(0, 16))

        # Trophy
        stars, star_lbl = star_rating(total_time)
        trophy = customtkinter.CTkFrame(
            self._results_frame, fg_color=CLR.BG,
            corner_radius=RADIUS.DEFAULT, border_width=1, border_color=CLR.BORDER,
        )
        trophy.grid(row=2, column=0, sticky="ew", padx=20, pady=(0, 16))
        trophy.grid_columnconfigure(0, weight=1)

        customtkinter.CTkLabel(trophy, text=stars, font=(FONT.P, 28), text_color=CLR.GOLD).grid(row=0, column=0, pady=(16, 2))
        customtkinter.CTkLabel(trophy, text=f"{total_time:.1f} seconds", font=(FONT.P, 52, "bold"), text_color=CLR.GOLD).grid(row=1, column=0, pady=(0, 2))
        customtkinter.CTkLabel(trophy, text=star_lbl, font=(FONT.P, 20, "bold"), text_color=CLR.SUCCESS).grid(row=2, column=0, pady=(0, 2))
        customtkinter.CTkLabel(trophy, text="Total Waktu", font=(FONT.P, 13), text_color=CLR.MUTED).grid(row=3, column=0, pady=(0, 16))

        is_duel = STATE.current_mode == "competition" or STATE.tournament_mode

        # Win/Lose banner (competition)
        if is_duel:
            wl = customtkinter.CTkFrame(
                self._results_frame, fg_color=CLR.BG,
                corner_radius=RADIUS.DEFAULT, border_width=1, border_color=CLR.BORDER,
            )
            wl.grid(row=3, column=0, sticky="ew", padx=20, pady=(0, 16))
            wl.grid_columnconfigure(0, weight=1)
            wl_text  = "⏳ Menunggu hasil lawan..." if STATE.is_multiplayer and STATE.current_room_code else "Mode Latihan"
            wl_color = CLR.ACCENT if STATE.is_multiplayer else CLR.MUTED
            self._winlose_lbl = customtkinter.CTkLabel(
                wl, text=wl_text,
                font=(FONT.P, 22, "bold"), text_color=wl_color,
            )
            self._winlose_lbl.grid(row=0, column=0, pady=18)
            if self._arcade_mode and self._arcade_final_winner in (1, 2):
                self._apply_match_result(
                    str(self._arcade_final_winner),
                    self._arcade_scores[1],
                    self._arcade_scores[2],
                )

        # Descriptive session insights; these do not claim a clinical score.
        stats = customtkinter.CTkFrame(self._results_frame, fg_color="transparent")
        stats.grid(row=4, column=0, sticky="ew", padx=20, pady=(0, 12))
        stats.grid_columnconfigure((0, 1, 2, 3), weight=1)
        insights = build_session_insights(self.timer_task_all)
        average_time = insights["average_time"]
        fastest_level = insights["fastest_level"]
        fastest_time = insights["fastest_time"]
        slowest_level = insights["slowest_level"]
        slowest_time = insights["slowest_time"]
        insights = (
            ("Rata-rata/Level", f"{average_time:.1f} seconds"),
            ("Tercepat", f"{fastest_time:.1f} seconds" if fastest_level else "-") ,
            ("Terlama", f"{slowest_time:.1f} seconds" if slowest_level else "-") ,
            ("Rentang Waktu", f"{fastest_time:.1f}-{slowest_time:.1f}s" if fastest_level else "-"),
        )
        for column, (title, value) in enumerate(insights):
            StatCard(stats, title, value).grid(
                row=0, column=column, padx=4, sticky="ew",
            )

        # Duel result (multiplayer)
        if STATE.is_multiplayer and STATE.current_room_code and not STATE.tournament_mode:
            self._build_duel_banner()
        if self._arcade_mode and self._arcade_final_winner in (1, 2):
            self._apply_match_result(
                str(self._arcade_final_winner),
                self._arcade_scores[1],
                self._arcade_scores[2],
            )

        # Per-question patterns and times
        attempted_questions = [
            record for record in self._question_results
            if record.status != "not_started"
        ]
        if attempted_questions:
            customtkinter.CTkLabel(
                self._results_frame, text="Soal pada Sesi Ini",
                font=(FONT.P, 14, "bold"), text_color=CLR.TEXT,
            ).grid(row=5, column=0, pady=(16, 6), sticky="w", padx=20)
            for index, record in enumerate(attempted_questions):
                PatternResultRow(
                    self._results_frame,
                    record.pattern,
                    record.status,
                    record.time_seconds,
                ).grid(
                    row=6 + index, column=0, sticky="ew", padx=20, pady=3,
                )

        self._ensure_results_action_bar(total_time)

        # Apply pending match result if arrived before dashboard
        if self._pending_match_result:
            w, p1s, p2s = self._pending_match_result
            self._pending_match_result = None
            self._apply_match_result(w, p1s, p2s)

    def _build_duel_banner(self):
        banner = customtkinter.CTkFrame(
            self._results_frame, fg_color=CLR.CARD,
            corner_radius=RADIUS.DEFAULT, border_width=1, border_color=CLR.BORDER,
        )
        banner.grid(row=4, column=0, sticky="ew", padx=20, pady=(8, 8))
        banner.grid_columnconfigure(0, weight=1)

        finish_text  = "⚡ Kamu selesai duluan!" if not self._opp_finished else "⚖️ Lawan selesai lebih dulu!"
        finish_color = CLR.SUCCESS if not self._opp_finished else CLR.WARNING
        customtkinter.CTkLabel(
            banner, text=finish_text,
            font=(FONT.P, 12, "bold"), text_color=finish_color,
        ).grid(row=0, column=0, pady=(14, 4))

        self._duel_result_lbl = customtkinter.CTkLabel(
            banner, text="Menunggu hasil lawan...",
            font=(FONT.P, 18, "bold"), text_color=CLR.ACCENT,
        )
        self._duel_result_lbl.grid(row=1, column=0, pady=(4, 8))

        scores = customtkinter.CTkFrame(banner, fg_color="transparent")
        scores.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 4))
        scores.grid_columnconfigure((0, 1), weight=1)
        self._p1_score_lbl = customtkinter.CTkLabel(scores, text="P1: --", font=(FONT.P, 13, "bold"), text_color=CLR.TEXT)
        self._p1_score_lbl.grid(row=0, column=0, sticky="w")
        self._p2_score_lbl = customtkinter.CTkLabel(scores, text="P2: --", font=(FONT.P, 13, "bold"), text_color=CLR.TEXT)
        self._p2_score_lbl.grid(row=0, column=1, sticky="e")

        if self._arcade_mode:
            p1_score, p2_score = self._arcade_scores[1], self._arcade_scores[2]
            self._p1_score_lbl.configure(text=f"P1: {p1_score}")
            self._p2_score_lbl.configure(text=f"P2: {p2_score}")
        if STATE.is_multiplayer and STATE.current_room_code:
            poll_duel_result(STATE.current_room_code, callback=self._on_duel_result)

    def _on_duel_result(self, decided: bool, data: dict):
        def _apply():
            try:
                if decided and data.get("winner"):
                    w   = data["winner"]
                    p1s = f"P1: {data.get('player1_score','--')}"
                    p2s = f"P2: {data.get('player2_score','--')}"
                    if self._p1_score_lbl: self._p1_score_lbl.configure(text=p1s)
                    if self._p2_score_lbl: self._p2_score_lbl.configure(text=p2s)
                    self._apply_match_result(w, data.get("player1_score",0), data.get("player2_score",0))
            except Exception:
                pass
        try:
            self.after(0, _apply)
        except Exception:
            pass

    def _apply_match_result(self, winner: str, p1s, p2s):
        my = str(STATE.player_num)
        if winner == "draw":
            txt, color = "🤝 SERI!", CLR.ACCENT
        elif winner == my:
            txt, color = "🏆 KAMU MENANG!", CLR.SUCCESS
        else:
            txt, color = "KAMU KALAH", CLR.DANGER
        if self._duel_result_lbl and self._duel_result_lbl.winfo_exists():
            self._duel_result_lbl.configure(text=txt, text_color=color)
        if self._winlose_lbl and self._winlose_lbl.winfo_exists():
            self._winlose_lbl.configure(text=txt, text_color=color)

    def _copy_results(self, total_time):
        lvl = sum(1 for t in self.timer_task_all if t > 0)
        text = f"BDT | Total: {total_time:.1f} seconds | Level: {lvl}/{MAX_LEVEL}"
        if self.timer_task_all:
            text += " | " + " ".join(
                f"P{i + 1}:{t:.1f} seconds"
                for i, t in enumerate(self.timer_task_all)
            )
        self.clipboard_clear()
        self.clipboard_append(text)
