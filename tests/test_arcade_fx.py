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
    def mark_completed(self, _elapsed: float) -> None:
        pass

    def mark_lost(self) -> None:
        pass


class _GameScreenArcadeHarness:
    from ui.game_screen import GameScreen

    _arcade_winner_num = staticmethod(GameScreen._arcade_winner_num)
    _apply_arcade_round_result = GameScreen._apply_arcade_round_result
    _arcade_player_names = GameScreen._arcade_player_names
    _cancel_arcade_fx = GameScreen._cancel_arcade_fx
    _on_arcade_fx_event = GameScreen._on_arcade_fx_event
    _show_arcade_point_animation = GameScreen._show_arcade_point_animation
    _advance_arcade_round = GameScreen._advance_arcade_round
    _enable_arcade_tiebreak_round = GameScreen._enable_arcade_tiebreak_round

    def __init__(self) -> None:
        self.current_question = 1
        self.current_variant = "P1-W-W-W-W"
        self.start_task = 0.0
        self._arcade_scores = {1: 0, 2: 0}
        self._arcade_history: list[int] = []
        self._arcade_match_finished = False
        self._arcade_tiebreak_pattern = None
        self._arcade_result_round = 0
        self._arcade_answer_lock = False
        self._arcade_answer_sent = False
        self._arcade_answer_streak = 0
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


if __name__ == "__main__":
    unittest.main()
