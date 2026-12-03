import unittest

from core.tug_state import (
    decode_tug_score,
    encode_tug_score,
    TugState,
    ease_tug_position,
    tug_marker_x,
)


class TugStateTests(unittest.TestCase):
    def test_player_directions(self):
        tug = TugState(pull_step=0.12)

        result = tug.apply_pull(1)
        self.assertEqual(result.new_position, 0.12)

        result = tug.apply_pull(2)
        self.assertEqual(result.new_position, 0.0)

    def test_reset(self):
        tug = TugState(pull_step=0.12)
        tug.apply_pull(1)
        tug.reset()
        self.assertEqual(tug.position, 0.0)
        self.assertIsNone(tug.winner)

    def test_player_one_wins_at_right_limit(self):
        tug = TugState(pull_step=0.12)

        for _ in range(9):
            result = tug.apply_pull(1)

        self.assertEqual(tug.position, 1.0)
        self.assertEqual(result.winner, 1)

        blocked = tug.apply_pull(1)
        self.assertFalse(blocked.changed)

    def test_player_two_wins_at_left_limit(self):
        tug = TugState(pull_step=0.12)

        for _ in range(9):
            result = tug.apply_pull(2)

        self.assertEqual(tug.position, -1.0)
        self.assertEqual(result.winner, 2)

    def test_set_position_is_clamped(self):
        tug = TugState()

        result = tug.set_position(5.0)
        self.assertEqual(result.new_position, 1.0)
        self.assertEqual(result.winner, 1)

    def test_invalid_player_is_rejected(self):
        tug = TugState()
        with self.assertRaises(ValueError):
            tug.apply_pull(3)

    def test_non_finite_position_is_rejected(self):
        tug = TugState()
        with self.assertRaises(ValueError):
            tug.set_position(float("inf"))

    def test_marker_maps_center_to_center_of_canvas(self):
        self.assertEqual(tug_marker_x(0.0, 28.0, 212.0), 120.0)

    def test_marker_maps_both_limits_to_canvas_edges(self):
        self.assertEqual(tug_marker_x(-1.0, 28.0, 212.0), 28.0)
        self.assertEqual(tug_marker_x(1.0, 28.0, 212.0), 212.0)

    def test_marker_position_is_clamped_by_canvas_helper(self):
        self.assertEqual(tug_marker_x(2.0, 28.0, 212.0), 212.0)
        self.assertEqual(tug_marker_x(-2.0, 28.0, 212.0), 28.0)

    def test_eased_animation_starts_ends_and_clamps_progress(self):
        self.assertEqual(ease_tug_position(0.0, 0.12, 0.0), 0.0)
        self.assertAlmostEqual(ease_tug_position(0.0, 0.12, 1.0), 0.12)
        self.assertAlmostEqual(ease_tug_position(0.0, 0.12, -1.0), 0.0)
        self.assertAlmostEqual(ease_tug_position(0.0, 0.12, 2.0), 0.12)

    def test_reset_clears_finished_winner(self):
        tug = TugState(pull_step=0.12)
        for _ in range(9):
            tug.apply_pull(1)
        self.assertEqual(tug.winner, 1)

        tug.reset()
        self.assertIsNone(tug.winner)
        self.assertEqual(tug.position, 0.0)

    def test_tug_score_encoding_round_trip(self):
        for position in (-1.0, -0.12, 0.0, 0.12, 1.0):
            encoded = encode_tug_score(position)
            self.assertAlmostEqual(decode_tug_score(encoded), position, places=2)

    def test_legacy_blocks_hit_is_not_decoded_as_tug_position(self):
        self.assertIsNone(decode_tug_score(12))


if __name__ == "__main__":
    unittest.main()
