"""
ui/game_screen.py — GameScreen: main game loop.

Thread model:
  CameraThread → frame_queue → DetectionThread → detection_queue
                                                        ↓
                              Main thread ← after(33, _poll)
                              [_check_answer + widget update ONLY]
"""

from __future__ import annotations
import queue
import hashlib
import math
import random
import threading
import time
import tkinter as tk
from typing import Any

import cv2
import customtkinter
import numpy as np
from PIL import Image, ImageTk

from config import (
    DISPLAY_HALF, HIDE_CAMERA, BUTTON_MODE, MAX_LEVEL, LEVEL_ANSWERS,
    CUSTOM_LEVELS,
    TUG_REQUIRED_FRAMES, TUG_COOLDOWN_MS, TUG_ANIMATION_MS,
    BASE_DIR,
)
from state import STATE
from ui.theme import CLR, FONT, RADIUS
from ui.arcade_fx import ArcadeAudioPlayer, ArcadeClashFX, ClashState, FX_BG
from ui.window_utils import maximize_window
from ui.widgets import SectionLabel, BorderedImageFrame, StatCard, PatternResultRow
from core.camera import CameraThread, open_camera
from core.detection import DetectionThread, DetectionResult
from core.random_pattern import (
    Pattern,
    pattern_from_detection_ids,
    random_session  ,
    random_deuce_pattern,
    render_pattern,
)
from core.session_results import SessionQuestionRecord
from core.tug_state import (
    TugState,
    decode_tug_score,
    ease_tug_position,
    encode_tug_score,
    tug_marker_x,
)
from core.audio import AUDIO_DIR, play_sfx, sfx_for_time, play_utterance_pair
from core.serial_reader import SerialReaderThread
from core.game_logic import (
    estimate_cognitive_age, compute_visuo_spatial,
    star_rating, log_exception, save_env_value,
)
from api.participants import submit_results, save_training_locally
from api.tournament import send_event as send_tournament_event
from api.duel import submit_result as submit_duel_result, poll_result as poll_duel_result
from api.client import fire_async


# ── Helpers ───────────────────────────────────────────────────────────────────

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


class GameScreen(customtkinter.CTk):

    def __init__(self, model: Any, face_assets: tuple):
        super().__init__()
        self.title("Block Design Test")
        self.configure(fg_color=CLR.BG)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self._model       = model
        self._face_assets = face_assets

        # ── Thread queues ─────────────────────────────────────────────────────
        self._frame_q     = queue.Queue(maxsize=2)
        self._detection_q = queue.Queue(maxsize=2)
        self._cam_thread: CameraThread | None       = None
        self._det_thread: DetectionThread | None    = None
        self._serial_thread: SerialReaderThread | None = None
        self._poll_job    = None
        self._game_running = False
        # WebSocket callbacks arrive on a worker thread. Queue them for the
        # Tk event loop instead of calling ``after`` from that thread.
        self._ws_message_q: queue.SimpleQueue[dict] = queue.SimpleQueue()
        self._ws_dispatch_job = None
        self._closing = False

        # ── Game state ────────────────────────────────────────────────────────
        self.current_question = 1
        self.current_variant  = ""
        self._arcade_mode = STATE.current_mode == "competition" or STATE.tournament_mode
        fixed_patterns = {
            level: pattern_from_detection_ids(
                level, LEVEL_ANSWERS[variant],
            )
            for level, variant in CUSTOM_LEVELS.items()
        }
        if self._arcade_mode:
            fixed_patterns = {}
        self._arcade_scores = {1: 0, 2: 0}
        self._arcade_result_round = 0
        self._arcade_answer_sent = False
        self._arcade_answer_streak = 0
        self._arcade_answer_lock = False
        self._arcade_overlay_job = None
        self._arcade_overlay_canvas = None
        self._arcade_final_winner: int | None = None
        self._arcade_history: list[int] = []
        self._arcade_match_finished = False
        self._arcade_fx: ArcadeClashFX | None = None
        self._arcade_audio: ArcadeAudioPlayer | None = (
            ArcadeAudioPlayer() if self._arcade_mode else None
        )

        room_key = STATE.tournament_room_code if STATE.tournament_mode else STATE.current_room_code
        self._arcade_room_code = room_key
        session_rng = None
        if self._arcade_mode:
            digest = hashlib.sha256(
                f"oamp-arcade:{room_key or 'local-arcade'}".encode("utf-8")
            ).digest()
            session_rng = random.Random(int.from_bytes(digest[:8], "big"))

        self._session_patterns = random_session(
            rng=session_rng,
            fixed_patterns=fixed_patterns,
        )
        self._arcade_tiebreak_pattern: Pattern | None = (
            random_deuce_pattern(
                rng=session_rng,
                excluded_patterns=self._session_patterns,
            )
            if self._arcade_mode else None
        )
        self._patterns_by_id: dict[str, Pattern] = {
            pattern.pattern_id: pattern for pattern in self._session_patterns
        }
        self._question_results = [
            SessionQuestionRecord(pattern) for pattern in self._session_patterns
        ]
        self.start_task       = 0.0
        self.timer_running    = False
        self.start_time       = 0.0

        self.timer_task_all:     list[float] = []
        self.cognitive_age_list: list[int]   = []
        self.variant_played_list: list[str]  = []

        # task flags — True = level belum selesai
        self._task_flags = {i: True for i in range(1, len(self._session_patterns) + 1)}

        # button mode
        self._image_visible   = False
        self._image_show_time: float | None = None
        self._img_display_dur = 5.0

        # multiplayer
        self._pending_match_start  = False
        self._match_start_countdown_started = False
        self._pending_match_result = None
        self._heartbeat_active     = False
        self._action_bar_built     = False
        self._voice_preview_active = False

        # opponent tracking
        self._opp_level    = 0
        self._opp_blocks   = 0
        self._opp_finished = False
        self._opp_name     = ""

        # tug of war
        self._tug_state = TugState()
        self._tug_anim_job = None
        self._tug_answer_streak = 0
        self._tug_confirmed_design: tuple[int, ...] | None = None
        self._tug_cooldown_until = 0.0
        self._tug_canvas = None
        self._tug_marker = None
        self._tug_label = None
        self._tug_visual_position = 0.0
        self._tug_sequence = 0
        self._tug_remote_sequences: dict[int, int] = {}
        self._tug_match_finished = False
        self._tug_marker_photo = None
        self._tug_marker_asset_cache = None

        self._build_ui()
        maximize_window(self)
        self._schedule_ws_dispatch()

        if BUTTON_MODE:
            self._serial_thread = SerialReaderThread()
            self._serial_thread.start()

        if STATE.is_multiplayer:
            self.button_0.configure(
                text="⏳ Menunggu lawan...", state="disabled", fg_color=CLR.CARD,
            )
            self._setup_ws()
            self.after(0, self._retry_send_ready)
            # RoomScreen only launches GameScreen after the server reports the
            # room as "playing" (both participants joined and marked ready).
            # Start from that confirmed transition instead of waiting for a
            # second WebSocket match_start message that some relays do not send.
            self._pending_match_start = True
            self.after(0, self._try_start_competition)

        maximize_window(self)

    # ── UI build ──────────────────────────────────────────────────────────────

    def _build_ui(self):
        if DISPLAY_HALF:
            self.geometry("960x560")
            self.grid_rowconfigure(0, weight=1)
            self.grid_rowconfigure(1, weight=0)
            self.grid_rowconfigure(2, weight=0)
        else:
            self.geometry("1200x800")
            self.grid_rowconfigure(0, weight=1)
            self.grid_rowconfigure(1, weight=0)

        self.grid_columnconfigure(0, weight=1)
        self.grid_columnconfigure(1, weight=1)

        self._top = customtkinter.CTkFrame(self, fg_color=CLR.BG)
        self._top.grid(row=0, column=0, columnspan=2, sticky="nsew",
                       padx=(0 if DISPLAY_HALF else 10),
                       pady=(0 if DISPLAY_HALF else 10))
        self._top.grid_columnconfigure(0, weight=1)
        self._top.grid_columnconfigure(1, weight=1)
        self._top.grid_rowconfigure(0, weight=1)
        self._top.grid_rowconfigure(1, weight=0)
        self._top.grid_rowconfigure(2, weight=0)

        self._content = customtkinter.CTkFrame(self._top, fg_color=CLR.BG)
        self._content.grid(row=0, column=0, columnspan=2, sticky="nsew")
        self._content.grid_columnconfigure(0, weight=1)
        self._content.grid_columnconfigure(1, weight=3 if not HIDE_CAMERA else 1)
        self._content.grid_rowconfigure(0, weight=1)

        self._build_left_panel()
        if not HIDE_CAMERA:
            self._build_camera_panel()
        self._build_tug_panel(self._top)

        # Exit button (always visible)
        self._exit_btn = customtkinter.CTkButton(
            self, text="✕ Keluar",
            font=(FONT.P, 12, "bold"), width=100, height=36,
            fg_color=CLR.CARD, hover_color=CLR.SUBTLE_BG,
            text_color=CLR.TEXT, corner_radius=RADIUS.DEFAULT,
            border_width=1, border_color=CLR.BORDER,
            command=self._switch_player,
        )
        self._exit_btn.place(relx=1.0, rely=0.0, anchor="ne", x=-12, y=8)

        # Start button
        btn_font = 30 if DISPLAY_HALF else 36
        btn_pady = 10 if DISPLAY_HALF else 20
        self._voice_preview_btn = customtkinter.CTkButton(
            self._top, text="UJI ABA-ABA",
            font=(FONT.P, 18, "bold"),
            fg_color=CLR.CARD, hover_color=CLR.SUBTLE_BG,
            text_color=CLR.TEXT, corner_radius=RADIUS.DEFAULT, height=56,
            border_width=1, border_color=CLR.BORDER,
            command=self._preview_start_voice,
        )
        self._voice_preview_btn.grid(
            row=2, column=0, padx=(20, 8), pady=btn_pady, sticky="ew",
        )
        self.button_0 = customtkinter.CTkButton(
            self._top, text="MULAI TES",
            font=(FONT.P, btn_font, "bold"),
            fg_color=CLR.ACCENT, hover_color=CLR.ACCENT2,
            text_color=CLR.FROST, corner_radius=RADIUS.DEFAULT, height=56,
            command=self._on_start_btn,
        )
        self.button_0.grid(
            row=2, column=1, padx=(8, 20), pady=btn_pady, sticky="ew",
        )

        # Status bar (half mode only)
        if DISPLAY_HALF:
            self._status_bar = customtkinter.CTkFrame(
                self, fg_color=CLR.CARD, height=44,
                border_width=1, border_color=CLR.SUBTLE_BORDER,
            )
            self._status_bar.grid(row=1, column=0, columnspan=2, sticky="ew")
            self._status_bar.grid_propagate(False)
            self._status_lbl = customtkinter.CTkLabel(
                self._status_bar,
                text=f"MODE: {STATE.current_mode.upper()}  |  LEVEL 1/{MAX_LEVEL}",
                font=(FONT.P, 12, "bold"), text_color=CLR.ACCENT, anchor="w",
            )
            self._status_lbl.pack(side="left", padx=20, pady=8)

        # Results action bar (pinned bottom, hidden until test done)
        action_row = 2 if DISPLAY_HALF else 1
        self._results_bar = customtkinter.CTkFrame(
            self, fg_color=CLR.CARD, height=72,
            border_width=1, border_color=CLR.SUBTLE_BORDER,
        )
        self._results_bar.grid(row=action_row, column=0, columnspan=2, sticky="ew")
        self._results_bar.grid_propagate(False)
        self._results_bar.grid_remove()

        # Countdown overlay
        self._countdown_lbl = customtkinter.CTkLabel(
            self, text="",
            font=(FONT.P, 80, "bold"), text_color=CLR.ACCENT, fg_color="transparent",
        )

        # Celebration flash
        self._celebration = customtkinter.CTkFrame(
            self._design_frame, fg_color=CLR.SUCCESS, corner_radius=RADIUS.DEFAULT,
        )
        self._celebration_lbl = customtkinter.CTkLabel(
            self._celebration, text="",
            font=(FONT.P, 38, "bold"), text_color=CLR.BG,
        )
        self._celebration_lbl.place(relx=0.5, rely=0.5, anchor="center")
        self._arcade_overlay_canvas = tk.Canvas(
            self, bg=FX_BG, highlightthickness=0, bd=0,
        )

    def _build_left_panel(self):
        px = 10 if DISPLAY_HALF else 20
        py = 10 if DISPLAY_HALF else 20

        left = customtkinter.CTkFrame(self._content, fg_color=CLR.BG)
        if HIDE_CAMERA:
            left.grid(row=0, column=0, columnspan=2, sticky="", padx=px, pady=py)
        else:
            left.grid(row=0, column=0, sticky="nsew", padx=px, pady=py)
        left.grid_rowconfigure(1, weight=1)
        left.grid_columnconfigure(1, weight=1)

        # Level header
        lvl_hdr = customtkinter.CTkFrame(left, fg_color="transparent")
        lvl_hdr.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 10))
        lvl_hdr.grid_columnconfigure(0, weight=1)

        self.level_text = customtkinter.CTkLabel(
            lvl_hdr, text="LEVEL 1 / 8",
            font=(FONT.P, 14, "bold"), text_color=CLR.ACCENT,
        )
        self.level_text.grid(row=0, column=0, sticky="w")

        self._opp_badge = customtkinter.CTkLabel(
            lvl_hdr, text="",
            font=(FONT.P, 12, "bold"), text_color=CLR.MUTED, anchor="e",
        )
        if STATE.is_multiplayer:
            self._opp_badge.configure(text="Lawan: --")
            self._opp_badge.grid(row=0, column=1, sticky="e")

        # Timer frame
        tw = 120 if DISPLAY_HALF else 150
        tf = 28  if DISPLAY_HALF else 32
        self._timer_frame = customtkinter.CTkFrame(
            left, corner_radius=RADIUS.DEFAULT, fg_color=CLR.BG,
            border_width=1, border_color=CLR.BORDER, width=tw,
        )
        self._timer_frame.grid(row=1, column=0, rowspan=2, padx=(0, 14), pady=10, sticky="ns")
        self._timer_frame.pack_propagate(False)

        customtkinter.CTkLabel(
            self._timer_frame, text="WAKTU",
            font=(FONT.P, 11, "bold"), text_color=CLR.MUTED,
        ).pack(pady=(16, 0))

        self.timer_label = customtkinter.CTkLabel(
            self._timer_frame, text="00:00",
            font=(FONT.P, tf, "bold"), text_color=CLR.ACCENT,
        )
        self.timer_label.pack(pady=(6, 4))

        self._danger_bar = customtkinter.CTkProgressBar(
            self._timer_frame, width=tw - 24, height=8, corner_radius=RADIUS.SMALL,
        )
        self._danger_bar.pack(pady=(0, 18))
        self._danger_bar.set(0.0)
        self._danger_bar.configure(
            progress_color=CLR.TEAL_SAFE, fg_color=CLR.SUBTLE_BORDER,
        )

        # Level badges
        self._badge_frame = customtkinter.CTkFrame(left, fg_color="transparent")
        self._badge_frame.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        self._badge_frame.grid_columnconfigure(tuple(range(8)), weight=1)
        self._badges: list[customtkinter.CTkLabel] = []
        for i in range(8):
            b = customtkinter.CTkLabel(
                self._badge_frame, text=str(i + 1),
                font=(FONT.P, 14, "bold"), width=44, height=44,
                fg_color=CLR.CARD, text_color=CLR.MUTED,
                corner_radius=RADIUS.DEFAULT,
            )
            b.grid(row=0, column=i, padx=2, pady=2)
            self._badges.append(b)

        # Design section label + image controls
        self._pattern_zoom = 1.0
        self._pattern_guides_var = customtkinter.BooleanVar(value=False)
        design_header = customtkinter.CTkFrame(left, fg_color="transparent")
        design_header.grid(row=0, column=1, padx=0, pady=(0, 5), sticky="ew")
        design_header.grid_columnconfigure(0, weight=1)
        customtkinter.CTkLabel(
            design_header, text="Block Design",
            font=(FONT.P, 14, "bold"), text_color=CLR.TEXT, anchor="w",
        ).grid(row=0, column=0, sticky="w")
        controls = customtkinter.CTkFrame(design_header, fg_color="transparent")
        controls.grid(row=0, column=1, sticky="e")
        customtkinter.CTkButton(
            controls, text="-", width=32, height=28,
            font=(FONT.P, 16, "bold"), command=lambda: self._change_pattern_zoom(-0.2),
        ).pack(side="left", padx=2)
        self._pattern_zoom_label = customtkinter.CTkLabel(
            controls, text="100%", width=48,
            font=(FONT.P, 10, "bold"), text_color=CLR.TEXT,
        )
        self._pattern_zoom_label.pack(side="left", padx=2)
        customtkinter.CTkButton(
            controls, text="+", width=32, height=28,
            font=(FONT.P, 16, "bold"), command=lambda: self._change_pattern_zoom(0.2),
        ).pack(side="left", padx=2)
        customtkinter.CTkButton(
            controls, text="Reset", width=54, height=28,
            font=(FONT.P, 10), command=self._reset_pattern_zoom,
        ).pack(side="left", padx=(6, 0))
        customtkinter.CTkSwitch(
            controls, text="Garis bantu", width=100, height=28,
            switch_width=36, switch_height=18, corner_radius=9, border_width=1,
            fg_color=CLR.SUBTLE_BORDER, progress_color=CLR.ACCENT,
            border_color=CLR.BORDER, button_color=CLR.FROST,
            button_hover_color=CLR.ACCENT2, text_color=CLR.TEXT,
            font=(FONT.P, 10), variable=self._pattern_guides_var,
            command=self._schedule_pattern_render,
        ).pack(side="left", padx=(8, 0))

        self._design_frame = BorderedImageFrame(left, border_width=1)
        self._design_frame.grid(row=1, column=1, padx=0, pady=0, sticky="nsew")
        self._design_frame.grid_propagate(False)

        from config import BASE_DIR
        _init_path = BASE_DIR / "FILES" / "banner_2x2.png"
        self._frame_w = 480 if DISPLAY_HALF else 700
        self._frame_h = 480 if DISPLAY_HALF else 700
        self._design_img_lbl = tk.Canvas(
            self._design_frame, background=CLR.BG, highlightthickness=0,
        )
        self._design_img_lbl.pack(expand=True, fill="both")
        self._pattern_photo = None
        self._pattern_render_job = None
        self._design_frame.bind("<Configure>", self._schedule_pattern_render)
        self._design_img_lbl.bind("<MouseWheel>", self._on_pattern_mousewheel)
        self._design_frame.bind("<MouseWheel>", self._on_pattern_mousewheel)
        self._design_img_lbl.bind("<ButtonPress-1>", self._start_pattern_pan)
        self._design_img_lbl.bind("<B1-Motion>", self._pan_pattern)

        try:
            self._pattern_source = Image.open(_init_path).convert("RGB")
            self._schedule_pattern_render()
        except Exception:
            pass

        # Results scrollable frame (hidden until test done)
        self._results_frame = customtkinter.CTkScrollableFrame(
            left, fg_color=CLR.CARD, corner_radius=RADIUS.DEFAULT,
            border_width=1, border_color=CLR.SUBTLE_BORDER,
        )
        self._results_frame.grid(row=1, column=1, padx=0, pady=0, sticky="nsew")
        self._results_frame.grid_columnconfigure(0, weight=1)
        self._results_frame.grid_remove()

    def _build_tug_panel(self, parent):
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
        if hasattr(self, "_tug_card"):
            self._tug_card.grid()
            if self._arcade_mode:
                self._refresh_arcade_score()
                return
            self.after_idle(self._draw_tug)

    def _hide_tug_panel(self):
        if hasattr(self, "_tug_card"):
            self._tug_card.grid_remove()

    def _draw_tug(self):
        if self._arcade_mode:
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
        if self._tug_match_finished:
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

    def _build_camera_panel(self):
        px = 10 if DISPLAY_HALF else 20
        py = (40, 10) if DISPLAY_HALF else (50, 20)

        SectionLabel(self._content, "Upper Table Camera").grid(
            row=0, column=1, padx=px, pady=0, sticky="nsew",
        )
        self._cam_frame = BorderedImageFrame(self._content, border_width=1)
        self._cam_frame.grid(row=0, column=1, padx=px, pady=py, sticky="nsew")
        self._cam_frame.grid_propagate(False)
        self._cam_frame.grid_rowconfigure(0, weight=1)
        self._cam_frame.grid_columnconfigure(0, weight=1)

        self._cam_label = customtkinter.CTkLabel(self._cam_frame, text="", anchor="center")
        self._cam_label.grid(row=0, column=0, sticky="nsew")

    def _change_pattern_zoom(self, delta: float):
        self._pattern_zoom = min(2.5, max(0.5, self._pattern_zoom + delta))
        self._pattern_zoom_label.configure(text=f"{round(self._pattern_zoom * 100)}%")
        self._schedule_pattern_render()

    def _reset_pattern_zoom(self):
        self._pattern_zoom = 1.0
        self._pattern_zoom_label.configure(text="100%")
        self._schedule_pattern_render()

    def _on_pattern_mousewheel(self, event):
        self._change_pattern_zoom(0.1 if event.delta > 0 else -0.1)
        return "break"

    def _start_pattern_pan(self, event):
        self._design_img_lbl.scan_mark(event.x, event.y)

    def _pan_pattern(self, event):
        self._design_img_lbl.scan_dragto(event.x, event.y, gain=1)

    def _schedule_pattern_render(self, _event=None):
        if self._pattern_render_job:
            self.after_cancel(self._pattern_render_job)
        self._pattern_render_job = self.after(40, self._render_pattern_image)

    def _render_pattern_image(self):
        self._pattern_render_job = None
        if BUTTON_MODE and self.current_variant and not self._image_visible:
            return
        source = getattr(self, "_pattern_source", None)
        if source is None:
            return
        panel_width = self._design_frame.winfo_width() - 12
        panel_height = self._design_frame.winfo_height() - 12
        if panel_width < 2 or panel_height < 2:
            return
        source_width, source_height = source.size
        fit_scale = min(panel_width / source_width, panel_height / source_height)
        scale = max(0.01, fit_scale * self._pattern_zoom)
        width = max(1, round(source_width * scale))
        height = max(1, round(source_height * scale))
        image = source.resize((width, height), Image.Resampling.LANCZOS)
        self._pattern_photo = ImageTk.PhotoImage(image)
        canvas = self._design_img_lbl
        canvas.configure(background=CLR.BG)
        canvas.delete("all")
        canvas_width = canvas.winfo_width()
        canvas_height = canvas.winfo_height()
        x = (canvas_width - width) // 2
        y = (canvas_height - height) // 2
        canvas.create_image(x, y, anchor="nw", image=self._pattern_photo)
        if self._pattern_guides_var.get():
            vertical_x = x + width / 2
            horizontal_y = y + height / 2
            guide_lines = (
                (vertical_x, y, vertical_x, y + height),
                (x, horizontal_y, x + width, horizontal_y),
            )
            for coordinates in guide_lines:
                canvas.create_line(*coordinates, fill=CLR.FROST, width=4)
                canvas.create_line(*coordinates, fill="#000000", width=2)
        canvas.configure(
            scrollregion=(0, 0, max(canvas_width, width), max(canvas_height, height)),
        )

    def _load_level_image(self, variant: str):
        pattern = self._patterns_by_id[variant]
        self._pattern_source = render_pattern(pattern)
        self._pattern_zoom = 1.0
        self._pattern_zoom_label.configure(text="100%")
        self._schedule_pattern_render()

        if BUTTON_MODE:
            self._image_visible   = True
            self._image_show_time = time.time()

    def _load_level_pattern(self, level: int):
        pattern = self._session_patterns[level - 1]
        self.current_variant = pattern.pattern_id
        self._question_results[level - 1].mark_started()
        self._load_level_image(self.current_variant)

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
        elapsed = round(max(0.0, time.time() - self.start_task), 2)
        self.timer_task_all.append(elapsed if winner == STATE.player_num else 0.0)
        self.variant_played_list.append(self.current_variant)
        record = self._question_results[round_num - 1]
        if winner == STATE.player_num:
            record.mark_completed(elapsed)
        else:
            record.mark_lost()
        self._task_flags[round_num] = False
        if round_num <= len(self._badges):
            self._update_badge(
                round_num,
                state="completed" if winner == STATE.player_num else "lost",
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
        self._arcade_fx = ArcadeClashFX(
            canvas,
            state,
            on_event=lambda name: self._on_arcade_fx_event(name, state),
        )
        self._arcade_fx.play(on_done=lambda: self._advance_arcade_round(round_num))

    def _advance_arcade_round(self, resolved_round: int):
        self._cancel_arcade_fx()
        self._arcade_overlay_job = None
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

    # ── Game flow ─────────────────────────────────────────────────────────────

    # def _on_start_btn(self):
    #     self.button_0.grid_remove()
    #     self._show_level_btn(self.current_question)
    #     play_sfx("countdown")
    #     self._show_countdown(3, on_done=self._start_game)
    
    def _on_start_btn(self):
        self.button_0.grid_remove()
        self._voice_preview_btn.grid_remove()
        self._show_level_btn(self.current_question)
        self.after(600, self._show_tug_panel)
        self._begin_match_countdown()

    def _preview_start_voice(self):
        if self._voice_preview_active:
            return

        self._voice_preview_active = True
        self._voice_preview_btn.configure(state="disabled")
        if not STATE.is_multiplayer:
            self.button_0.configure(state="disabled")

        def _play_preview():
            play_sfx("countdown", wait=True)
            self.after(0, self._finish_voice_preview)

        threading.Thread(target=_play_preview, daemon=True).start()

    def _finish_voice_preview(self):
        self._voice_preview_active = False
        self._voice_preview_btn.configure(state="normal")
        if not STATE.is_multiplayer:
            self.button_0.configure(state="normal")
        elif self._pending_match_start:
            self._try_start_competition()

    def _begin_match_countdown(self):
        threading.Thread(
            target=lambda: play_sfx("countdown"),
            daemon=True,
        ).start()
        self._show_countdown(3, on_done=self._start_game, interval_ms=1000)

    def _start_game(self):
        self._reset_tug_state()
        if self._arcade_mode:
            self._cancel_arcade_fx()
            self._arcade_scores = {1: 0, 2: 0}
            self._arcade_history = []
            self._arcade_match_finished = False
            self._arcade_result_round = 0
            self._arcade_answer_sent = False
            self._arcade_answer_lock = False
            self._arcade_final_winner = None
            if self._arcade_overlay_canvas is not None:
                self._arcade_overlay_canvas.place_forget()
        self._show_tug_panel()
        self._refresh_arcade_score()
        self._load_level_pattern(self.current_question)
        self.start_task = time.time()
        _fire_event("level_start", level=1)

        if STATE.tournament_mode and STATE.tournament_room_code:
            send_tournament_event(STATE.tournament_room_code, "match_started")

        self._start_threads()
        self._reset_timer()
        self._start_timer()
        self._start_heartbeat()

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

    def _start_threads(self):
        self._cam_thread = CameraThread(
            self._frame_q,
            mirror_x=STATE.camera_mirror_x,
            mirror_y=STATE.camera_mirror_y,
            zoom=STATE.camera_zoom,
            calibration=STATE.camera_calibration,
            brightness=STATE.camera_brightness,
            contrast=STATE.camera_contrast,
            saturation=STATE.camera_saturation,
        )
        self._det_thread = DetectionThread(
            self._model, self._is_bantal(),
            self._frame_q, self._detection_q,
            face_assets=self._face_assets,
        )
        self._cam_thread.start()
        self._det_thread.start()
        self._game_running = True
        self._schedule_poll()

    def _is_bantal(self) -> bool:
        from config import USE_BANTAL_MODEL
        return USE_BANTAL_MODEL

    def _stop_threads(self):
        self._game_running = False
        if self._poll_job:
            self.after_cancel(self._poll_job)
            self._poll_job = None
        if self._cam_thread:
            self._cam_thread.stop()
        if self._det_thread:
            self._det_thread.stop()

    # ── Poll loop (main thread entry point) ───────────────────────────────────

    def _schedule_poll(self):
        if self._game_running:
            self._poll_job = self.after(33, self._poll)

    def _poll(self):
        result: DetectionResult | None = None
        while not self._detection_q.empty():
            try:
                result = self._detection_q.get_nowait()
            except queue.Empty:
                break

        if result is not None:
            if self._arcade_fx is None:
                self._update_cam_display(result.img_display)
            if result.is_complete:
                self._check_answer(result.sorted_design)

        self._handle_button_mode()
        self._schedule_poll()

    # # ── Answer check (state machine, no I/O) ─────────────────────────────────

    # def _check_answer(self, sorted_design: list):
    #     lvl = self.current_question
    #     if not self._task_flags.get(lvl, False):
    #         return
    #     expected = LEVEL_ANSWERS.get(self.current_variant, [])
    #     if sorted_design != expected:
    #         return

    #     # Level complete
    #     elapsed = round(time.time() - self.start_task, 2)
    #     self.timer_task_all.append(elapsed)
    #     self.cognitive_age_list.append(estimate_cognitive_age(elapsed))
    #     self.variant_played_list.append(self.current_variant)
    #     self._task_flags[lvl] = False

    #     print(f"TASK {lvl} COMPLETED in {elapsed}s")
    #     threading.Thread(target=lambda: play_sfx("correct"), daemon=True).start()
    #     _fire_event("level_complete", level=lvl, time_sec=elapsed)
    #     self._update_badge(lvl, state="completed")

    #     if lvl >= self.max_level:
    #         def _finish_level_audio():
    #             play_sfx(sfx_for_time(elapsed), wait=True)
    #             self.after(0, self.end_test)

    #         threading.Thread(target=_finish_level_audio, daemon=True).start()
    #         return

    #     # Advance
    #     self.current_question = lvl + 1
    #     self.current_variant  = get_variant(self.current_question)
    #     self._load_level_image(self.current_variant)
    #     self._current_level_btn.grid_remove()
    #     self._show_level_btn(self.current_question)
    #     self.start_task = time.time()
    #     _fire_event("level_start", level=self.current_question)
    #     self._reset_timer()
    #     self._start_timer()
    #     def _play_level_transition_audio():
    #         play_sfx(sfx_for_time(elapsed), wait=True)
    #         play_sfx("next_level", level=self.current_question, wait=True)

    #     threading.Thread(
    #         target=_play_level_transition_audio,
    #         daemon=True,
    #     ).start()

    # @property
    # def max_level(self) -> int:
    #     return MAX_LEVEL

    def _check_arcade_answer(self, sorted_design: list):
        if self._arcade_answer_lock or not self._task_flags.get(self.current_question, False):
            return
        expected = self._patterns_by_id[self.current_variant].detection_design
        if tuple(sorted_design) != expected:
            self._arcade_answer_streak = 0
            return
        self._arcade_answer_streak += 1
        if self._arcade_answer_streak >= TUG_REQUIRED_FRAMES:
            self._submit_arcade_answer()

    def _check_answer(self, sorted_design: list): 
        if self._arcade_mode:
            self._check_arcade_answer(sorted_design)
            return
        lvl = self.current_question 
        if not self._task_flags.get(lvl, False): 
            return 
        expected = self._patterns_by_id[self.current_variant].detection_design

        now = time.monotonic()
        if now < self._tug_cooldown_until:
            return
        if self._tug_confirmed_design is not None:
            self._tug_confirmed_design = None
            self._tug_answer_streak = 0

        if tuple(sorted_design) != expected:
            self._tug_answer_streak = 0
            self._tug_confirmed_design = None
            return

        design_key = tuple(sorted_design)
        if self._tug_confirmed_design == design_key:
            return

        self._tug_answer_streak += 1
        if self._tug_answer_streak < TUG_REQUIRED_FRAMES:
            return

        self._tug_confirmed_design = design_key
        self._tug_answer_streak = 0
        self._tug_cooldown_until = time.monotonic() + (TUG_COOLDOWN_MS / 1000.0)
        self._apply_tug_pull(STATE.player_num)

        # Level complete 
        elapsed = round(time.time() - self.start_task, 2) 
        self.timer_task_all.append(elapsed) 
        self.cognitive_age_list.append(estimate_cognitive_age(elapsed)) 
        self.variant_played_list.append(self.current_variant) 
        self._question_results[lvl - 1].mark_completed(elapsed)
        self._task_flags[lvl] = False 

        print(f"TASK {lvl} COMPLETED in {elapsed}s") 

        _fire_event("level_complete", level=lvl, time_sec=elapsed)
        self._update_badge(lvl, state="completed")

        # KONDISI 1: Jika sudah Level Terakhir (Level 8 / max_level)
        if lvl >= self.max_level:
            def _finish_level_audio():
                # Level 8: HANYA memanggil suara selesai (tanpa correct)
                play_sfx("complete", wait=True)  # Memutar selesai.wav secara utuh
                self.after(0, self.end_test)

            threading.Thread(
                target=_finish_level_audio,
                daemon=True
            ).start()
            return
        
        # Advance 
        self.current_question = lvl + 1 
        self._load_level_pattern(self.current_question)
        self._show_level_btn(self.current_question) 
        self.start_task = time.time() 
        _fire_event("level_start", level=self.current_question) 
        self._reset_timer() 
        self._start_timer() 

        def _play_level_transition_audio():
            correct_path = AUDIO_DIR / "sfx_correct.wav"
            next_path = AUDIO_DIR / f"lanjut_lvl{self.current_question}.wav"

            if correct_path.is_file() and next_path.is_file():
                play_utterance_pair(correct_path, next_path)
                return

            play_sfx("correct", wait=True)
            play_sfx("next_level", level=self.current_question, wait=True)

        threading.Thread(
            target=_play_level_transition_audio,
            daemon=True,
        ).start()

    @property 
    def max_level(self) -> int: 
        return MAX_LEVEL

    # ── Skip ──────────────────────────────────────────────────────────────────

    def skip_current_level(self, event=None):
        if self._arcade_mode:
            return
        lvl = self.current_question
        if not self.timer_running or not self._task_flags.get(lvl, False):
            return
        print(f">>> Level {lvl} SURRENDERED")
        threading.Thread(target=lambda: play_sfx("skip"), daemon=True).start()

        self.timer_task_all.append(0.0)
        self._question_results[lvl - 1].mark_skipped()
        self._task_flags[lvl] = False
        self._update_badge(lvl, state="completed")
        _fire_event("level_complete", level=lvl, time_sec=0.0)

        self.current_question = lvl + 1
        if self.current_question <= self.max_level:
            self._load_level_pattern(self.current_question)
            self._show_level_btn(self.current_question)
            self.start_task = time.time()
            _fire_event("level_start", level=self.current_question)
            self._reset_timer()
            self._start_timer()
        else:
            self.end_test()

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
        self._show_celebration("TES SELESAI!", duration=2500)
        self.after(2500, lambda: self._finish_test(
            total_time, age_real, age_cog, visuo_spatial,
        ))

    def _finish_test(self, total_time, age_real, age_cog, visuo_spatial):
        uid    = STATE.current_participant_uid
        times  = self.timer_task_all
        insights = build_session_insights(times)

        payload = {
            "uid":           uid,
            "mode":          "tournament" if STATE.tournament_mode else STATE.current_mode,
            "nick_name":     STATE.nick_name,
            "gender":        STATE.gender_code,
            "age":           age_real,
            **{f"task{i+1:02d}": float(times[i]) if i < len(times) else 0.0
               for i in range(8)},
            "task_avg":      insights["average_time"],
            "session_insights": insights,
            "cognitive_age": age_cog,
            "visuo_spatial": visuo_spatial,
            "cog_age_list":  list(self.cognitive_age_list),
            "variant_list":  self.variant_played_list,
            "client_ts":     int(time.time()),
        }
        if self._arcade_mode:
            payload.update({
                "arcade_score": self._arcade_scores[STATE.player_num],
                "arcade_opponent_score": self._arcade_scores[3 - STATE.player_num],
                "arcade_winner": self._arcade_final_winner,
            })

        result_thread = None
        if uid:
            result_thread = submit_results(uid, payload)
            self._results_save_message = "Data sesi dikirim ke web"
        else:
            payload["question_results"] = [
                record.to_payload() for record in self._question_results
            ]
            save_training_locally(payload)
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

        self._build_results_dashboard(age_real, total_time, age_cog, visuo_spatial)

    # ── Results dashboard ─────────────────────────────────────────────────────

    def _build_results_dashboard(self, age_real, total_time, age_cog, visuo_spatial):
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

        # Action bar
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

    # ── Camera display ────────────────────────────────────────────────────────

    def _update_cam_display(self, frame: np.ndarray):
        if HIDE_CAMERA or not hasattr(self, "_cam_label"):
            return
        try:
            cw = self._cam_frame.winfo_width()
            ch = self._cam_frame.winfo_height()
            if cw < 2 or ch < 2:
                return
            h, w  = frame.shape[:2]
            scale = min(cw / w, ch / h)
            if scale < 1.0:
                frame = cv2.resize(
                    frame, (int(w * scale), int(h * scale)),
                    interpolation=cv2.INTER_LINEAR,
                )
            imgtk = ImageTk.PhotoImage(image=Image.fromarray(frame))
            self._last_photo = imgtk  # prevent GC
            self._cam_label.configure(image=imgtk)
        except Exception:
            pass

    # ── Button mode ───────────────────────────────────────────────────────────

    def _handle_button_mode(self):
        if not BUTTON_MODE:
            return
        if self._image_visible and self._image_show_time:
            if time.time() - self._image_show_time >= self._img_display_dur:
                self._design_img_lbl.delete("all")
                self._design_img_lbl.configure(background="gray")
                self._image_visible   = False
                self._image_show_time = None

        if self._serial_thread:
            msg = self._serial_thread.get_message()
            if msg == "disable_image" and not self._image_visible:
                self._load_level_image(self.current_variant)

    # ── Timer ─────────────────────────────────────────────────────────────────

    def _update_timer(self):
        if self.timer_running:
            elapsed = time.time() - self.start_time
            m, s    = int(elapsed // 60), int(elapsed % 60)
            self.timer_label.configure(text=f"{m:02d}:{s:02d}")
            if elapsed < 40:
                color = CLR.TEAL_SAFE
            elif elapsed < 60:
                color = CLR.ACCENT
            else:
                color = CLR.DANGER
            self._danger_bar.configure(progress_color=color)
            self._danger_bar.set(min(elapsed / 80.0, 1.0))
            self.after(200, self._update_timer)

    def _start_timer(self):
        if not self.timer_running:
            self.start_time    = time.time()
            self.timer_running = True
            self._update_timer()

    def _reset_timer(self):
        self.timer_label.configure(text="00:00")
        self.timer_running = False
        self._danger_bar.set(0.0)
        self._danger_bar.configure(progress_color=CLR.TEAL_SAFE)

    # ── Level UI ──────────────────────────────────────────────────────────────

    def _show_level_btn(self, level: int):
        label = "TIE-BREAK x2" if self._arcade_mode and level >= 9 else f"LEVEL {level} / {MAX_LEVEL}"
        if hasattr(self, "_status_lbl"):
            self._status_lbl.configure(
                text=f"MODE: {STATE.current_mode.upper()}  |  {label}",
            )
        self.level_text.configure(
            text=(f"TIE-BREAK x2 • {level}/9"
                  if self._arcade_mode and level >= 9
                  else f"LEVEL {level} / {MAX_LEVEL}"),
        )
        self._update_badge(level, state="active")

    def _update_badge(self, level: int, state: str = "active"):
        for i, badge in enumerate(self._badges):
            n = i + 1
            if n < level:
                badge.configure(text="✓", fg_color=CLR.LEVEL_DONE, text_color=CLR.TEXT)
            elif n == level:
                if state == "active":
                    badge.configure(text=str(n), fg_color=CLR.LEVEL_ACTIVE, text_color=CLR.TEXT)
                elif state in ("lost", "skipped"):
                    badge.configure(text="×", fg_color=CLR.DANGER, text_color=CLR.TEXT)
                else:
                    badge.configure(text="✓", fg_color=CLR.LEVEL_DONE, text_color=CLR.TEXT)
            else:
                badge.configure(text=str(n), fg_color=CLR.CARD, text_color=CLR.MUTED)

    # ── Countdown + celebration ───────────────────────────────────────────────

    def _show_countdown(self, count: int, on_done=None, interval_ms: int = 800):
        if count > 0:
            self._countdown_lbl.place(relx=0.5, rely=0.5, anchor="center")
            self._countdown_lbl.configure(text=str(count))
            self.after(
                interval_ms,
                lambda: self._show_countdown(count - 1, on_done, interval_ms),
            )
        else:
            self._countdown_lbl.configure(text="GO!")
            self.after(400, self._countdown_lbl.place_forget)
            if on_done:
                self.after(400, on_done)

    def _show_celebration(self, text: str = "HEBAT!", duration: int = 1200):
        self._celebration_lbl.configure(text=text)
        self._celebration.place(relx=0, rely=0, relwidth=1, relheight=1)
        self._celebration.lift()
        self.after(duration, self._celebration.place_forget)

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

    # ── Navigation ────────────────────────────────────────────────────────────

    def _retry(self):
        self._reset_tug_state()
        STATE.reset_opponent()
        STATE.close_ws()
        self.destroy()

        if STATE.current_mode == "competition":
            STATE.is_multiplayer = True
            from ui.room_screen import RoomScreen
            room = RoomScreen()
            room.mainloop()
            if not room.room_ready:
                return

        _launch_game(self._model, self._face_assets)

    def _switch_player(self):
        self._reset_tug_state()
        STATE.full_reset()
        self.destroy()
        _relaunch_from_input(self._model, self._face_assets)

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def _on_close(self):
        self._reset_tug_state()
        self._stop_heartbeat()
        self._stop_threads()
        STATE.close_ws()
        self.cleanup()
        self.destroy()

    def cleanup(self):
        self._closing = True
        if self._ws_dispatch_job:
            try:
                self.after_cancel(self._ws_dispatch_job)
            except Exception:
                pass
            self._ws_dispatch_job = None
        self._cancel_arcade_fx()
        if getattr(self, "_arcade_audio", None) is not None:
            try:
                self._arcade_audio.close()
            except Exception:
                pass
            self._arcade_audio = None
        for job_name in ("_arcade_overlay_job",):
            job = getattr(self, job_name, None)
            if job:
                try:
                    self.after_cancel(job)
                except Exception:
                    pass
                setattr(self, job_name, None)
        self._stop_threads()
        if self._serial_thread:
            self._serial_thread.stop()
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    def destroy(self):
        self._stop_heartbeat()
        self.cleanup()
        super().destroy()

    def report_callback_exception(self, exc, val, tb):
        log_exception("Tk callback (GameScreen)", exc, val, tb)


# ── Module-level launch helpers (dipakai oleh _retry / _switch_player) ────────

def _launch_game(model, face_assets):
    app = GameScreen(model, face_assets)
    app.bind("<Return>", app.skip_current_level)
    maximize_window(app)
    app.mainloop()


def _relaunch_from_input(model, face_assets):
    from ui.input_screen import InputScreen
    inp = InputScreen(model=model, face_assets=face_assets)
    inp.after(200, inp.start_camera_preview)
    maximize_window(inp)
    inp.mainloop()
    if not STATE.nick_name:
        return

    if STATE.current_mode == "competition":
        STATE.is_multiplayer = True
        from ui.room_screen import RoomScreen
        room = RoomScreen()
        room.mainloop()
        if not room.room_ready:
            return

    _launch_game(model, face_assets)
