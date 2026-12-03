import unittest

from ui.game_screen import GameScreen


class CountdownLabel:
    def __init__(self):
        self.text = ""
        self.placement = None

    def place(self, *, relx, rely, anchor):
        self.placement = (relx, rely, anchor)

    def configure(self, *, text):
        self.text = text

    def place_forget(self):
        pass


class CountdownHarness:
    _show_countdown = GameScreen._show_countdown

    def __init__(self):
        self._countdown_lbl = CountdownLabel()
        self.jobs = []

    def after(self, delay_ms, callback):
        self.jobs.append((delay_ms, callback))


class GameCountdownTests(unittest.TestCase):
    def test_voice_countdown_waits_for_go_before_starting(self):
        screen = CountdownHarness()
        started = []

        screen._show_countdown(
            3,
            on_done=lambda: started.append(True),
            interval_ms=1000,
        )

        for expected in ("2", "1", "GO!"):
            delay_ms, callback = screen.jobs.pop(0)
            self.assertEqual(delay_ms, 1000)
            callback()
            self.assertEqual(screen._countdown_lbl.text, expected)
            self.assertEqual(started, [])

        hide_delay, hide_countdown = screen.jobs.pop(0)
        start_delay, start_game = screen.jobs.pop(0)
        self.assertEqual((hide_delay, start_delay), (400, 400))
        hide_countdown()
        start_game()
        self.assertEqual(started, [True])


if __name__ == "__main__":
    unittest.main()
