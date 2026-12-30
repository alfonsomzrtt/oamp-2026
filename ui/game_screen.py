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
    TUG_REQUIRED_FRAMES, TUG_COOLDOWN_MS,
    BASE_DIR,
)
from state import STATE
from ui.theme import CLR, FONT, RADIUS
from ui.arcade_fx import ArcadeAudioPlayer, FX_BG
from ui.training_fx import (
    TrainingCelebrationOverlay,
    TrainingComboToast,
    combo_toast_spec,
    skip_toast_spec,
)
from ui.game_multiplayer import GameMultiplayerMixin, _fire_event, tug_player_labels
from ui.game_results import GameResultsMixin, build_session_insights
from ui.window_utils import maximize_window
from ui.widgets import SectionLabel, BorderedImageFrame
from core.camera import CameraThread
from core.detection import DetectionThread, DetectionResult
from core.random_pattern import (
    Pattern,
    pattern_from_detection_ids,
    random_session,
    random_deuce_pattern,
    render_pattern,
)
from core.session_results import SessionQuestionRecord
from core.tug_state import TugState
from core.audio import AUDIO_DIR, play_sfx, play_utterance_pair
from core.serial_reader import SerialReaderThread
from core.game_logic import estimate_cognitive_age, log_exception
from api.tournament import send_event as send_tournament_event


class GameScreen(GameMultiplayerMixin, GameResultsMixin, customtkinter.CTk):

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
            ArcadeAudioPlayer() if (self._arcade_mode or self._is_training_mode) else None
        )
        self._training_combo = 0
        self._training_max_combo = 0
        self._training_progress_bar = None
        self._training_results_frame = None
        self._combo_toast: TrainingComboToast | None = None
        self._celebration_overlay: TrainingCelebrationOverlay | None = None
        self._arcade_submitted_elapsed: float | None = None
        self._arcade_paused_elapsed: float = 0.0
        self._arcade_finishing_after_loss: bool = False
        self._arcade_waiting_opponent: bool = False
        self._arcade_waiting_round: int | None = None
        self._arcade_loser_done_rounds: set[int] = set()
        self._arcade_wait_fallback_job = None
        self._arcade_last_clash_state = None
        self._arcade_wait_overlay = None
        self._arcade_wait_lbl = None
        self._arcade_force_next_btn = None
        self._arcade_skip_btn = None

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
        if self._is_training_mode:
            self._training_results_frame = customtkinter.CTkScrollableFrame(
                self._top, fg_color=CLR.BG, corner_radius=0,
            )
            self._training_results_frame.grid(
                row=0, column=0, columnspan=2, sticky="nsew",
            )
            self._training_results_frame.grid_columnconfigure(0, weight=1)
            self._training_results_frame.grid_remove()
            self._combo_toast = TrainingComboToast(self)
            self._celebration_overlay = TrainingCelebrationOverlay(self)

        # Winner waiting overlay (Arcade mode while loser finishes pattern)
        self._arcade_wait_overlay = customtkinter.CTkFrame(
            self, fg_color=CLR.BG, corner_radius=0,
        )
        wait_card = customtkinter.CTkFrame(
            self._arcade_wait_overlay, fg_color=CLR.CARD,
            corner_radius=RADIUS.DEFAULT, border_width=1, border_color=CLR.BORDER,
        )
        wait_card.place(relx=0.5, rely=0.5, anchor="center")
        self._arcade_wait_lbl = customtkinter.CTkLabel(
            wait_card,
            text="Menunggu lawan menyelesaikan pola...",
            font=(FONT.P, 26, "bold"), text_color=CLR.ACCENT,
        )
        self._arcade_wait_lbl.pack(padx=36, pady=(28, 8))
        customtkinter.CTkLabel(
            wait_card,
            text="Waktu penyelesaianmu sudah tercatat — menunggu lawan selesai...",
            font=(FONT.P, 14), text_color=CLR.MUTED,
        ).pack(padx=36, pady=(0, 20))
        self._arcade_force_next_btn = customtkinter.CTkButton(
            wait_card, text="Lanjut Paksa",
            font=(FONT.P, 14, "bold"),
            fg_color=CLR.WARNING, hover_color=CLR.ACCENT2,
            text_color=CLR.BG, corner_radius=RADIUS.DEFAULT, height=42,
            command=self._force_advance_arcade_waiting,
        )

        # Loser skip button (Arcade mode after opponent scores)
        self._arcade_skip_btn = customtkinter.CTkButton(
            self, text="Lewati Pola (Enter)",
            font=(FONT.P, 13, "bold"),
            fg_color=CLR.WARNING, hover_color=CLR.ACCENT2,
            text_color=CLR.BG, corner_radius=RADIUS.DEFAULT, height=40,
            command=self.skip_current_level,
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

        if self._is_training_mode:
            self._training_progress_bar = customtkinter.CTkProgressBar(
                lvl_hdr, height=6, corner_radius=RADIUS.PILL,
                fg_color=CLR.SUBTLE_BORDER, progress_color=CLR.SUCCESS,
            )
            self._training_progress_bar.grid(
                row=1, column=0, columnspan=2, sticky="ew", pady=(6, 0),
            )
            self._training_progress_bar.set(0.0)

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

    # ── Game flow ─────────────────────────────────────────────────────────────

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
        self._training_combo = 0
        self._training_max_combo = 0
        if self._training_progress_bar is not None:
            self._training_progress_bar.set(0.0)
        if self._arcade_mode:
            self._cancel_arcade_fx()
        if getattr(self, "_combo_toast", None) is not None:
            self._combo_toast.cancel()
        if getattr(self, "_celebration_overlay", None) is not None:
            self._celebration_overlay.cancel()
            self._arcade_scores = {1: 0, 2: 0}
            self._arcade_history = []
            self._arcade_match_finished = False
            self._arcade_result_round = 0
            self._arcade_answer_sent = False
            self._arcade_answer_lock = False
            self._arcade_final_winner = None
            self._arcade_submitted_elapsed = None
            self._arcade_paused_elapsed = 0.0
            self._arcade_finishing_after_loss = False
            self._arcade_waiting_opponent = False
            self._arcade_waiting_round = None
            self._arcade_last_clash_state = None
            self._arcade_loser_done_rounds.clear()
            self._hide_arcade_waiting_overlay()
            if self._arcade_skip_btn is not None:
                self._arcade_skip_btn.place_forget()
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

    # ── Answer check (state machine, no I/O) ─────────────────────────────────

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
        if not self._is_training_mode:
            self._apply_tug_pull(STATE.player_num)

        # Level complete 
        elapsed = round(time.time() - self.start_task, 2) 
        self.timer_task_all.append(elapsed) 
        self.cognitive_age_list.append(estimate_cognitive_age(elapsed)) 
        self.variant_played_list.append(self.current_variant) 
        self._question_results[lvl - 1].mark_completed(elapsed)
        self._task_flags[lvl] = False 

        if self._is_training_mode:
            self._training_combo += 1
            self._training_max_combo = max(self._training_max_combo, self._training_combo)
            if self._training_progress_bar is not None:
                self._training_progress_bar.set(min(1.0, lvl / self.max_level))
            if self._combo_toast is not None:
                self._combo_toast.show(
                    combo_toast_spec(
                        self._training_combo,
                        elapsed,
                        lvl,
                        self.max_level,
                    ),
                    self._arcade_audio,
                )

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
    def _is_training_mode(self) -> bool:
        return (
            not self._arcade_mode
            and not STATE.is_multiplayer
            and not STATE.tournament_mode
        )

    @property 
    def max_level(self) -> int: 
        return MAX_LEVEL

    # ── Skip ──────────────────────────────────────────────────────────────────

    def skip_current_level(self, event=None):
        if self._arcade_mode:
            if getattr(self, "_arcade_finishing_after_loss", False):
                self._complete_arcade_after_loss(skipped=True)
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

        if self._is_training_mode:
            self._training_combo = 0
            if self._training_progress_bar is not None:
                self._training_progress_bar.set(min(1.0, lvl / self.max_level))
            if self._combo_toast is not None:
                self._combo_toast.show(skip_toast_spec(lvl), self._arcade_audio)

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

    def _start_timer(self, start_offset: float = 0.0):
        if not self.timer_running:
            self.start_time    = time.time() - max(0.0, start_offset)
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
        if getattr(self, "_combo_toast", None) is not None:
            self._combo_toast.cancel()
        if getattr(self, "_celebration_overlay", None) is not None:
            self._celebration_overlay.cancel()
        if getattr(self, "_arcade_audio", None) is not None:
            try:
                self._arcade_audio.close()
            except Exception:
                pass
            self._arcade_audio = None
        for job_name in ("_arcade_overlay_job", "_arcade_wait_fallback_job"):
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
