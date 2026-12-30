import json
import tempfile
import tkinter as tk
import unittest
from pathlib import Path

from core.training_progress import (
    SessionTrendPoint,
    build_training_summary,
    load_participant_training_history,
)
from ui.training_fx import (
    SessionTrendChart,
    TrainingCelebrationOverlay,
    TrainingComboToast,
    combo_toast_spec,
    skip_toast_spec,
)


class TrainingProgressTests(unittest.TestCase):
    def test_load_history_matches_uid_sorts_and_excludes_current_ts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Oldest matching session
            (root / "training_u1_100.json").write_text(
                json.dumps({
                    "uid": "U-1",
                    "mode": "training",
                    "nick_name": "Andi",
                    "client_ts": 100,
                    "session_insights": {
                        "total_time": 120.0,
                        "average_time": 15.0,
                        "completed_levels": 8,
                    },
                }),
                encoding="utf-8",
            )
            # Newer matching session
            (root / "training_u1_200.json").write_text(
                json.dumps({
                    "uid": "U-1",
                    "mode": "training",
                    "nick_name": "Andi",
                    "client_ts": 200,
                    "task_avg": 12.5,
                    "task01": 12.5,
                }),
                encoding="utf-8",
            )
            # Current session (to be excluded)
            (root / "training_u1_300.json").write_text(
                json.dumps({
                    "uid": "U-1",
                    "mode": "training",
                    "nick_name": "Andi",
                    "client_ts": 300,
                    "session_insights": {
                        "total_time": 88.0,
                        "average_time": 11.0,
                        "completed_levels": 8,
                    },
                }),
                encoding="utf-8",
            )
            # Different mode / different user / corrupt JSON
            (root / "competition_u1_150.json").write_text(
                json.dumps({"uid": "U-1", "mode": "competition", "client_ts": 150, "task_avg": 9.0}),
                encoding="utf-8",
            )
            (root / "training_u2_150.json").write_text(
                json.dumps({"uid": "U-2", "mode": "training", "client_ts": 150, "task_avg": 9.0}),
                encoding="utf-8",
            )
            (root / "corrupt.json").write_text("{bad json", encoding="utf-8")

            history = load_participant_training_history(
                root, uid="U-1", nick_name="Andi", exclude_timestamp=300,
            )

        self.assertEqual([p.timestamp for p in history], [100, 200])
        self.assertEqual([p.average_time for p in history], [15.0, 12.5])

    def test_load_history_falls_back_to_case_insensitive_nickname(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "training_100.json").write_text(
                json.dumps({
                    "uid": "",
                    "mode": "training",
                    "nick_name": "Budi",
                    "client_ts": 100,
                    "task_avg": 14.0,
                    "task01": 14.0,
                }),
                encoding="utf-8",
            )
            history = load_participant_training_history(root, uid="", nick_name="budi")

        self.assertEqual(len(history), 1)
        self.assertEqual(history[0].average_time, 14.0)

    def test_build_summary_first_session(self):
        summary = build_training_summary(
            times=[11.0, 12.0, 9.0, 10.0, 11.0, 10.5, 11.5, 13.0],
            max_combo=8,
            history=[],
            current_ts=500,
        )
        self.assertTrue(summary.is_first_session)
        self.assertFalse(summary.is_personal_best)
        self.assertIsNone(summary.delta_vs_previous)
        self.assertEqual(summary.total_sessions, 1)
        self.assertEqual(len(summary.trend_points), 1)
        self.assertTrue(summary.trend_points[0].is_current)
        badge_titles = [b.title for b in summary.badges]
        self.assertIn("8× Sapu Bersih", badge_titles)
        self.assertIn("Tangan Kilat", badge_titles)
        self.assertLessEqual(len(summary.badges), 3)

    def test_build_summary_personal_best_and_caps_at_seven_points(self):
        history = [
            SessionTrendPoint(timestamp=i * 100, total_time=100.0, average_time=12.5 + (i % 2), completed_levels=8)
            for i in range(1, 10)
        ]
        summary = build_training_summary(
            times=[8.0] * 8,
            max_combo=8,
            history=history,
            current_ts=1000,
            max_points=7,
        )
        self.assertFalse(summary.is_first_session)
        self.assertTrue(summary.is_personal_best)
        self.assertLess(summary.delta_vs_previous, 0)
        self.assertLess(summary.delta_pct_vs_previous, 0)
        self.assertEqual(len(summary.trend_points), 7)
        self.assertTrue(summary.trend_points[-1].is_current)
        self.assertEqual(summary.badges[0].title, "Rekor Baru")
        self.assertLessEqual(len(summary.badges), 3)


class ComboToastSpecTests(unittest.TestCase):
    def test_escalating_tiers_and_speed_tag(self):
        t1 = combo_toast_spec(1, 12.0, level=1)
        t2 = combo_toast_spec(2, 11.0, level=2)
        t3 = combo_toast_spec(3, 9.2, level=3)
        t4 = combo_toast_spec(5, 8.5, level=5)
        t5 = combo_toast_spec(8, 7.9, level=8)

        self.assertEqual((t1.tier, t2.tier, t3.tier, t4.tier, t5.tier), (1, 2, 3, 4, 5))
        self.assertEqual(t1.speed_tag, "")
        self.assertIn("KILAT", t3.speed_tag)
        self.assertTrue(t4.has_speed_lines)
        self.assertTrue(t5.full_confetti)
        self.assertIn("SAPU BERSIH", t5.title)

    def test_skip_toast_is_neutral(self):
        spec = skip_toast_spec(4)
        self.assertEqual(spec.tier, 0)
        self.assertEqual(spec.sfx_clips, ())


class TrainingFXWidgetTests(unittest.TestCase):
    def test_combo_toast_celebration_and_trend_chart_render_without_tclerror(self):
        root = tk.Tk()
        root.withdraw()
        root.geometry("900x600")
        try:
            toast = TrainingComboToast(root)
            for tier_streak, elapsed, level in ((1, 22.0, 1), (8, 7.5, 8)):
                toast.show(combo_toast_spec(tier_streak, elapsed, level, 8), None)
                root.update()
                toast.cancel()

            done_called = []
            overlay = TrainingCelebrationOverlay(root)
            overlay.play("LATIHAN SELESAI!", "HEBAT!", None, on_done=lambda: done_called.append(True))
            root.update()
            overlay.cancel()

            # Single-session chart
            s1 = build_training_summary([12.0] * 8, 8, [], current_ts=100)
            c1 = SessionTrendChart(root, s1)
            c1.pack(fill="both", expand=True)
            root.update()
            c1.destroy()

            # Multi-session chart
            hist = [
                SessionTrendPoint(100, 100.0, 12.5, 8),
                SessionTrendPoint(200, 88.0, 11.0, 8),
            ]
            s2 = build_training_summary([9.5] * 8, 8, hist, current_ts=300)
            c2 = SessionTrendChart(root, s2)
            c2.pack(fill="both", expand=True)
            root.update()
            c2.destroy()
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
