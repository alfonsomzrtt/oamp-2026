import unittest

from ui.game_screen import tug_player_labels


class TugPlayerLabelTests(unittest.TestCase):
    def test_training_shows_participant_instead_of_player_two(self):
        self.assertEqual(
            tug_player_labels("toto21", player_num=1, is_competition=False),
            ("toto21", ""),
        )

    def test_competition_keeps_two_player_labels_for_player_one(self):
        self.assertEqual(
            tug_player_labels("toto21", player_num=1, is_competition=True),
            ("Pemain 2", "toto21"),
        )

    def test_competition_keeps_two_player_labels_for_player_two(self):
        self.assertEqual(
            tug_player_labels("toto21", player_num=2, is_competition=True),
            ("toto21", "Pemain 1"),
        )


if __name__ == "__main__":
    unittest.main()
