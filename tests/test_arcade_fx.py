import unittest
from pathlib import Path

from ui.arcade_fx import (
    ArcadeAudioPlayer,
    ArcadeClashFX,
    ClashState,
    match_point_players,
    round_point_value,
)


class _FakeCanvas:
    def __init__(self, width: int = 1100, height: int = 640) -> None:
        self._width = width
        self._height = height
        self.items: list[tuple] = []
        self.after_jobs: dict[str, object] = {}
        self.cancelled: list[str] = []
        self._next_id = 1

    def winfo_exists(self) -> bool:
        return True

    def winfo_width(self) -> int:
        return self._width

    def winfo_height(self) -> int:
        return self._height

    def delete(self, _tag: str) -> None:
        self.items.clear()

    def create_rectangle(self, *args, **kwargs) -> int:
        self.items.append(("rect", args, kwargs))
        return len(self.items)

    def create_polygon(self, *args, **kwargs) -> int:
        self.items.append(("poly", args, kwargs))
        return len(self.items)

    def create_oval(self, *args, **kwargs) -> int:
        self.items.append(("oval", args, kwargs))
        return len(self.items)

    def create_line(self, *args, **kwargs) -> int:
        self.items.append(("line", args, kwargs))
        return len(self.items)

    def create_text(self, *args, **kwargs) -> int:
        self.items.append(("text", args, kwargs))
        return len(self.items)

    def move(self, *args) -> None:
        self.items.append(("move", args, {}))

    def after(self, _ms: int, callback) -> str:
        job_id = f"job-{self._next_id}"
        self._next_id += 1
        self.after_jobs[job_id] = callback
        return job_id

    def after_cancel(self, job_id: str) -> None:
        self.cancelled.append(job_id)
        self.after_jobs.pop(job_id, None)


class ArcadeStateAndRulesTests(unittest.TestCase):
    def test_round_point_value(self):
        self.assertEqual(round_point_value(1, 8), 1)
        self.assertEqual(round_point_value(8, 8), 1)
        self.assertEqual(round_point_value(9, 9), 2)

    def test_match_point_players(self):
        self.assertEqual(match_point_players({1: 4, 2: 3}, 8, 8), (1,))
        self.assertEqual(match_point_players({1: 4, 2: 4}, 9, 9), (1, 2))
        self.assertEqual(match_point_players({1: 5, 2: 2}, 8, 8), ())
        self.assertEqual(match_point_players({1: 4, 2: 2}, 7, 8), (1,))
        self.assertEqual(match_point_players({1: 3, 2: 3}, 7, 8), ())

    def test_clash_state_streak_and_names(self):
        state = ClashState(
            winner=1,
            point_value=1,
            scores_before={1: 2, 2: 1},
            local_player=2,
            round_num=4,
            total_rounds=8,
            history=[2, 1, 1],
            player_names={1: "Budi", 2: "Sari"},
        )
        self.assertEqual(state.streak, 3)
        self.assertEqual(state.scores_after, {1: 3, 2: 1})
        self.assertFalse(state.match_over)
        self.assertEqual(state.display_name(1), "Budi")
        self.assertEqual(state.role_tag(1), "LAWAN")
        self.assertEqual(state.role_tag(2), "KAMU")

    def test_final_round_match_over_and_winner(self):
        # Round 8 tied 4-4 does NOT end the match -> triggers round 9 tie-break
        tied = ClashState(
            winner=2,
            point_value=1,
            scores_before={1: 4, 2: 3},
            local_player=1,
            round_num=8,
            total_rounds=8,
            history=[1, 2, 1, 2, 1, 1, 2],
        )
        self.assertFalse(tied.match_over)
        self.assertEqual(tied.scores_after, {1: 4, 2: 4})

        # Round 8 non-tied 5-3 ends the match with margin >= 2
        decided = ClashState(
            winner=1,
            point_value=1,
            scores_before={1: 4, 2: 3},
            local_player=1,
            round_num=8,
            total_rounds=8,
            history=[1, 2, 1, 2, 1, 1, 2],
        )
        self.assertTrue(decided.match_over)
        self.assertEqual(decided.scores_after, {1: 5, 2: 3})
        self.assertEqual(decided.final_winner, 1)

        # Round 9 tie-break awards 2 points -> 4-6 (margin 2)
        tiebreak = ClashState(
            winner=2,
            point_value=2,
            scores_before={1: 4, 2: 4},
            local_player=1,
            round_num=9,
            total_rounds=9,
            history=[1, 2, 1, 2, 1, 1, 2, 2],
        )
        self.assertTrue(tiebreak.match_over)
        self.assertEqual(tiebreak.scores_after, {1: 4, 2: 6})
        self.assertEqual(tiebreak.final_winner, 2)


class ArcadeClashFXTests(unittest.TestCase):
    def test_render_all_phases_without_board_or_errors(self):
        canvas = _FakeCanvas()
        state = ClashState(
            winner=1,
            point_value=1,
            scores_before={1: 3, 2: 2},
            local_player=1,
            round_num=6,
            total_rounds=8,
            history=[1, 2, 1, 2, 1],
        )
        fx = ArcadeClashFX(canvas, state, seed=42)
        for t in (
            0.0,
            fx.T_IMPACT,
            fx.T_IMPACT + 0.02,
            fx.T_TOKEN + 0.2,
            fx.T_NEXT + 0.2,
            fx.T_READY + 0.2,
            fx.T_SET + 0.2,
            fx.T_GO + 0.2,
            fx.duration,
        ):
            fx.render(t)
            self.assertGreater(len(canvas.items), 0)

        # Idle scene shows VS emblem instead of 2x2 matrix labels
        idle_fx = ArcadeClashFX(
            canvas,
            ClashState(winner=0, scores_before={1: 3, 2: 2}, round_num=6),
            seed=42,
        )
        idle_fx.render(0.0)
        texts = [
            args[2] if len(args) > 2 else kwargs.get("text")
            for kind, args, kwargs in canvas.items
            if kind == "text"
        ]
        self.assertIn("VS", texts)
        for removed_label in ("TL", "TR"):
            self.assertNotIn(removed_label, texts)

    def test_final_round_renders_and_fires_events_once(self):
        canvas = _FakeCanvas()
        events: list[str] = []
        state = ClashState(
            winner=2,
            point_value=2,
            scores_before={1: 4, 2: 4},
            local_player=2,
            round_num=9,
            total_rounds=9,
            history=[1, 2, 1, 2, 1, 2, 1, 2],
        )
        fx = ArcadeClashFX(canvas, state, on_event=events.append, seed=7)
        fx.render(fx.duration)
        fx._fire_events(fx.duration + 1.0)
        fx._fire_events(fx.duration + 2.0)

        self.assertEqual(
            events,
            ["windup", "impact", "combo", "token_1", "token_2", "game"],
        )

    def test_cancel_stops_pending_after_job(self):
        canvas = _FakeCanvas()
        fx = ArcadeClashFX(canvas, ClashState(winner=1))
        fx.play()
        self.assertIsNotNone(fx._job)
        job_id = fx._job
        fx.cancel()
        self.assertIsNone(fx._job)
        self.assertIn(job_id, canvas.cancelled)

    def test_point_only_mode_omits_countdown_and_game_events(self):
        canvas = _FakeCanvas()
        events: list[str] = []
        state = ClashState(
            winner=1,
            point_value=1,
            scores_before={1: 1, 2: 0},
            local_player=1,
            round_num=2,
            total_rounds=8,
            history=[1],
        )
        fx = ArcadeClashFX(canvas, state, on_event=events.append, seed=3, mode="point_only")
        for i in range(11):
            t = fx.duration * (i / 10)
            fx.render(t)
            fx._fire_events(t + 0.05)

        self.assertEqual(events, ["windup", "impact", "combo", "token_1"])
        for forbidden in ("round_card", "ready", "set", "go", "game"):
            self.assertNotIn(forbidden, events)

    def test_countdown_only_mode_fires_only_countdown_or_game_events(self):
        canvas = _FakeCanvas()
        events_round: list[str] = []
        round_state = ClashState(
            winner=1,
            point_value=1,
            scores_before={1: 1, 2: 0},
            local_player=1,
            round_num=2,
            total_rounds=8,
            history=[1],
        )
        fx_round = ArcadeClashFX(
            canvas, round_state, on_event=events_round.append, seed=3, mode="countdown_only",
        )
        for i in range(11):
            t = fx_round.duration * (i / 10)
            fx_round.render(t)
            fx_round._fire_events(t + 0.05)
        self.assertEqual(events_round, ["round_card", "ready", "set", "go"])

        events_final: list[str] = []
        final_state = ClashState(
            winner=1,
            point_value=1,
            scores_before={1: 4, 2: 3},
            local_player=1,
            round_num=8,
            total_rounds=8,
            history=[1, 2, 1, 2, 1, 1, 2],
        )
        fx_final = ArcadeClashFX(
            canvas, final_state, on_event=events_final.append, seed=3, mode="countdown_only",
        )
        for i in range(11):
            t = fx_final.duration * (i / 10)
            fx_final.render(t)
            fx_final._fire_events(t + 0.05)
        self.assertEqual(events_final, ["game"])


class ArcadeAudioMappingTests(unittest.TestCase):
    def test_resolve_clip_name_respects_local_perspective(self):
        win_state = ClashState(winner=1, local_player=1, round_num=3)
        lose_state = ClashState(winner=1, local_player=2, round_num=3)
        neutral_state = ClashState(winner=1, local_player=0, round_num=3)

        self.assertEqual(
            ArcadeAudioPlayer.resolve_clip_name("impact", win_state),
            "02_impact_win.wav",
        )
        self.assertEqual(
            ArcadeAudioPlayer.resolve_clip_name("impact", lose_state),
            "03_impact_lose.wav",
        )
        self.assertEqual(
            ArcadeAudioPlayer.resolve_clip_name("impact", neutral_state),
            "02_impact_win.wav",
        )
        self.assertEqual(
            ArcadeAudioPlayer.resolve_clip_name("token_2", win_state),
            "05_coin_2_double.wav",
        )

        final_lose = ClashState(
            winner=1,
            point_value=2,
            scores_before={1: 4, 2: 3},
            local_player=2,
            round_num=8,
            total_rounds=8,
        )
        self.assertEqual(
            ArcadeAudioPlayer.resolve_clip_name("game", final_lose),
            "12_match_lose_outro.wav",
        )
        self.assertTrue(Path("sfx").is_dir())


class _FakeOverlayCanvas(_FakeCanvas):
    def __init__(self) -> None:
        super().__init__()
        self._w = ".!arcade_overlay"
        self.placed: dict[str, object] | None = None
        self.raised: list[str] = []
        self.tk = self

    def call(self, cmd: str, widget_path: str) -> None:
        if cmd == "raise":
            self.raised.append(widget_path)

    def place(self, **kwargs) -> None:
        self.placed = kwargs

    def place_forget(self) -> None:
        self.placed = None

    def update_idletasks(self) -> None:
        pass


class _DummyRecord:
    def __init__(self) -> None:
        self.status = "not_started"
        self.time_seconds: float | None = None

    def mark_started(self) -> None:
        self.status = "in_progress"

    def mark_completed(self, elapsed: float) -> None:
        self.status = "completed"
        self.time_seconds = elapsed

    def mark_skipped(self) -> None:
        self.status = "skipped"
        self.time_seconds = None

    def mark_lost(self, elapsed: float | None = None) -> None:
        self.status = "lost"
        self.time_seconds = elapsed


class _FakeWS:
    def __init__(self) -> None:
        self.connected = True
        self.sent: list[dict] = []

    def send(self, msg: dict) -> None:
        self.sent.append(msg)


class _GameScreenArcadeHarness:
    from ui.game_screen import GameScreen

    _arcade_winner_num = staticmethod(GameScreen._arcade_winner_num)
    _apply_arcade_round_result = GameScreen._apply_arcade_round_result
    _arcade_player_names = GameScreen._arcade_player_names
    _cancel_arcade_fx = GameScreen._cancel_arcade_fx
    _on_arcade_fx_event = GameScreen._on_arcade_fx_event
    _show_arcade_point_animation = GameScreen._show_arcade_point_animation
    _start_arcade_next_round_countdown = GameScreen._start_arcade_next_round_countdown
    _on_arcade_fx_done = GameScreen._on_arcade_fx_done
    _show_arcade_waiting_overlay = GameScreen._show_arcade_waiting_overlay
    _hide_arcade_waiting_overlay = GameScreen._hide_arcade_waiting_overlay
    _enter_arcade_finishing_after_loss = GameScreen._enter_arcade_finishing_after_loss
    _complete_arcade_after_loss = GameScreen._complete_arcade_after_loss
    _send_arcade_loser_done = GameScreen._send_arcade_loser_done
    _on_arcade_loser_done_received = GameScreen._on_arcade_loser_done_received
    _handle_ws = GameScreen._handle_ws
    _advance_arcade_round = GameScreen._advance_arcade_round
    _enable_arcade_tiebreak_round = GameScreen._enable_arcade_tiebreak_round

    def __init__(self) -> None:
        self._arcade_mode = True
        self.current_question = 1
        self.current_variant = "P1-W-W-W-W"
        self.start_task = 0.0
        self.timer_running = True
        self._arcade_scores = {1: 0, 2: 0}
        self._arcade_history: list[int] = []
        self._arcade_match_finished = False
        self._arcade_tiebreak_pattern = None
        self._arcade_result_round = 0
        self._arcade_answer_lock = False
        self._arcade_answer_sent = False
        self._arcade_answer_streak = 0
        self._arcade_submitted_elapsed: float | None = None
        self._arcade_paused_elapsed: float = 0.0
        self._arcade_finishing_after_loss: bool = False
        self._arcade_waiting_opponent: bool = False
        self._arcade_waiting_round: int | None = None
        self._arcade_loser_done_rounds: set[int] = set()
        self._arcade_wait_fallback_job = None
        self._arcade_last_clash_state = None
        self._arcade_fx = None
        self._arcade_audio = None
        self._arcade_overlay_job = None
        self._arcade_final_winner = None
        self._arcade_overlay_canvas = _FakeOverlayCanvas()
        self._session_patterns = [object() for _ in range(8)]
        self._patterns_by_id = {}
        self._question_results = [_DummyRecord() for _ in range(8)]
        self._task_flags = {i: True for i in range(1, 9)}
        self._badges = []
        self.timer_task_all: list[float] = []
        self.variant_played_list: list[str] = []
        self._opp_name = "Budi"
        self.end_test_calls: list[bool] = []

    def _update_badge(self, _round_num: int, state: str = "active") -> None:
        pass

    def _reset_timer(self) -> None:
        self.timer_running = False

    def _start_timer(self, start_offset: float = 0.0) -> None:
        self.timer_running = True

    def _show_level_btn(self, _level: int) -> None:
        pass

    def _load_level_pattern(self, _level: int) -> None:
        pass

    def _render_pattern_image(self) -> None:
        pass

    def after_idle(self, _cb) -> None:
        pass

    def _refresh_arcade_score(self) -> None:
        pass

    def end_test(self, skip_celebration: bool = False) -> None:
        self.end_test_calls.append(skip_celebration)


class GameScreenArcadeIntegrationTests(unittest.TestCase):
    def test_apply_round_result_snapshots_scores_and_history_and_takes_over_window(self):
        screen = _GameScreenArcadeHarness()
        screen._apply_arcade_round_result({
            "round": 1,
            "winner_num": 1,
            "point_value": 1,
            "p1_score": 1,
            "p2_score": 0,
        })

        self.assertEqual(screen._arcade_history, [1])
        self.assertEqual(
            screen._arcade_overlay_canvas.placed,
            {"relx": 0, "rely": 0, "relwidth": 1, "relheight": 1},
        )
        self.assertIsNotNone(screen._arcade_fx)
        state = screen._arcade_fx.state
        self.assertEqual(state.scores_before, {1: 0, 2: 0})
        self.assertEqual(state.scores_after, {1: 1, 2: 0})
        self.assertEqual(state.history, [])

        screen._cancel_arcade_fx()
        self.assertIsNone(screen._arcade_fx)

    def test_advance_arcade_round_final_round_skips_extra_celebration(self):
        screen = _GameScreenArcadeHarness()
        screen._arcade_scores = {1: 5, 2: 3}
        screen._arcade_match_finished = True
        screen._arcade_overlay_canvas.place(relx=0, rely=0, relwidth=1, relheight=1)

        screen._advance_arcade_round(8)

        self.assertEqual(screen._arcade_final_winner, 1)
        self.assertEqual(screen.end_test_calls, [True])
        self.assertIsNone(screen._arcade_overlay_canvas.placed)

    def test_round_8_tie_4_4_enables_round_9_tiebreak(self):
        from core.random_pattern import random_deuce_pattern

        screen = _GameScreenArcadeHarness()
        screen.current_question = 8
        screen._arcade_scores = {1: 4, 2: 3}
        screen._arcade_tiebreak_pattern = random_deuce_pattern()
        screen._apply_arcade_round_result({
            "round": 8,
            "winner_num": 2,
            "point_value": 1,
            "p1_score": 4,
            "p2_score": 4,
            "match_finished": False,
        })
        self.assertFalse(screen._arcade_match_finished)
        self.assertEqual(len(screen._session_patterns), 9)
        self.assertTrue(screen._task_flags[9])
        screen._cancel_arcade_fx()

    def test_winner_locks_solve_time_and_waits_for_loser_without_adding_wait_time(self):
        from state import STATE

        orig_player = STATE.player_num
        STATE.player_num = 1
        try:
            screen = _GameScreenArcadeHarness()
            screen._arcade_submitted_elapsed = 8.45
            screen._apply_arcade_round_result({
                "round": 1,
                "winner_num": 1,
                "point_value": 1,
                "p1_score": 1,
                "p2_score": 0,
            })
            self.assertEqual(screen.timer_task_all, [8.45])
            self.assertEqual(screen._question_results[0].status, "completed")
            self.assertEqual(screen._question_results[0].time_seconds, 8.45)
            self.assertEqual(screen._arcade_fx.mode, "point_only")

            screen._on_arcade_fx_done(1, 1)
            self.assertTrue(screen._arcade_waiting_opponent)
            self.assertEqual(screen._arcade_waiting_round, 1)
            self.assertEqual(screen.current_question, 1)

            screen._handle_ws({
                "type": "arcade_loser_done",
                "player_num": 2,
                "round": 1,
                "elapsed": 15.2,
                "skipped": False,
            })
            self.assertFalse(screen._arcade_waiting_opponent)
            self.assertIsNotNone(screen._arcade_fx)
            self.assertEqual(screen._arcade_fx.mode, "countdown_only")
            self.assertEqual(screen.current_question, 1)
            screen._arcade_fx._on_done()
            self.assertEqual(screen.current_question, 2)
            self.assertEqual(screen.timer_task_all, [8.45])
        finally:
            STATE.player_num = orig_player

    def test_winner_advances_via_score_update_fallback_idempotently(self):
        from state import STATE

        orig_player = STATE.player_num
        STATE.player_num = 1
        try:
            screen = _GameScreenArcadeHarness()
            screen._arcade_waiting_opponent = True
            screen._arcade_waiting_round = 1
            screen._handle_ws({
                "type": "score_update",
                "player_num": 2,
                "game_score": 1,
                "blocks_hit": -1001,
            })
            self.assertFalse(screen._arcade_waiting_opponent)
            self.assertEqual(screen.current_question, 2)

            # Duplicate signal should be ignored idempotently
            screen._handle_ws({
                "type": "arcade_loser_done",
                "player_num": 2,
                "round": 1,
                "elapsed": 14.0,
                "skipped": False,
            })
            self.assertEqual(screen.current_question, 2)
        finally:
            STATE.player_num = orig_player

    def test_loser_continues_after_fx_and_records_solve_time(self):
        import time as _time
        from state import STATE

        orig_player = STATE.player_num
        orig_ws = STATE.ws_client
        STATE.player_num = 1
        fake_ws = _FakeWS()
        STATE.ws_client = fake_ws
        try:
            screen = _GameScreenArcadeHarness()
            screen.start_task = _time.time() - 5.0
            screen._apply_arcade_round_result({
                "round": 1,
                "winner_num": 2,
                "point_value": 1,
                "p1_score": 0,
                "p2_score": 1,
            })
            # Loser has NOT recorded time_task_all yet during FX
            self.assertEqual(screen.timer_task_all, [])
            self.assertGreaterEqual(screen._arcade_paused_elapsed, 4.9)

            screen._on_arcade_fx_done(1, 2)
            self.assertTrue(screen._arcade_finishing_after_loss)
            self.assertFalse(screen._arcade_answer_lock)
            self.assertTrue(screen.timer_running)

            screen._complete_arcade_after_loss(skipped=False)
            self.assertFalse(screen._arcade_finishing_after_loss)
            self.assertEqual(len(screen.timer_task_all), 1)
            self.assertGreaterEqual(screen.timer_task_all[0], 4.9)
            self.assertEqual(screen._question_results[0].status, "lost")
            self.assertEqual(screen._question_results[0].time_seconds, screen.timer_task_all[0])
            self.assertEqual(screen._arcade_fx.mode, "countdown_only")
            self.assertEqual(screen.current_question, 1)
            screen._arcade_fx._on_done()
            self.assertEqual(screen.current_question, 2)
            self.assertEqual(
                [msg["type"] for msg in fake_ws.sent],
                ["arcade_loser_done", "score_update"],
            )
            self.assertEqual(fake_ws.sent[1]["blocks_hit"], -1001)
        finally:
            STATE.player_num = orig_player
            STATE.ws_client = orig_ws

    def test_loser_manual_skip_records_zero_and_notifies_opponent(self):
        from state import STATE

        orig_player = STATE.player_num
        orig_ws = STATE.ws_client
        STATE.player_num = 1
        fake_ws = _FakeWS()
        STATE.ws_client = fake_ws
        try:
            screen = _GameScreenArcadeHarness()
            screen._arcade_finishing_after_loss = True
            screen._complete_arcade_after_loss(skipped=True)

            self.assertEqual(screen.timer_task_all, [0.0])
            self.assertEqual(screen._question_results[0].status, "skipped")
            self.assertIsNone(screen._question_results[0].time_seconds)
            self.assertEqual(screen.current_question, 2)
            self.assertTrue(fake_ws.sent[0]["skipped"])
        finally:
            STATE.player_num = orig_player
            STATE.ws_client = orig_ws

    def test_race_condition_loser_done_before_fx_finishes_advances_immediately(self):
        from state import STATE

        orig_player = STATE.player_num
        STATE.player_num = 1
        try:
            screen = _GameScreenArcadeHarness()
            screen._arcade_submitted_elapsed = 6.0
            screen._apply_arcade_round_result({
                "round": 1,
                "winner_num": 1,
                "point_value": 1,
                "p1_score": 1,
                "p2_score": 0,
            })
            # Loser finishes while winner's FX is still playing
            screen._handle_ws({
                "type": "arcade_loser_done",
                "player_num": 2,
                "round": 1,
                "elapsed": 9.0,
                "skipped": False,
            })
            screen._on_arcade_fx_done(1, 1)
            self.assertFalse(screen._arcade_waiting_opponent)
            self.assertEqual(screen._arcade_fx.mode, "countdown_only")
            self.assertEqual(screen.current_question, 1)
            screen._arcade_fx._on_done()
            self.assertEqual(screen.current_question, 2)
        finally:
            STATE.player_num = orig_player


if __name__ == "__main__":
    unittest.main()
