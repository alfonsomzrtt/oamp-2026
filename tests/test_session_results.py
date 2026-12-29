import json
import unittest

from core.random_pattern import FaceClass, Pattern
from core.session_results import SessionQuestionRecord


class SessionQuestionRecordTests(unittest.TestCase):
    def setUp(self):
        pattern = Pattern(
            1,
            (FaceClass.RED, FaceClass.WHITE, FaceClass.WHITE, FaceClass.RED),
            "P1-R-W-W-R",
        )
        self.record = SessionQuestionRecord(pattern)

    def test_completed_question_serializes_pattern_and_elapsed_time(self):
        self.record.mark_started()
        self.record.mark_completed(12.34)

        payload = self.record.to_payload()
        serialized = json.loads(json.dumps(payload))

        self.assertEqual(serialized["level"], 1)
        self.assertEqual(serialized["pattern_id"], "P1-R-W-W-R")
        self.assertEqual(
            serialized["cells"],
            [["red", "white"], ["white", "red"]],
        )
        self.assertEqual(serialized["status"], "completed")
        self.assertEqual(serialized["time_seconds"], 12.34)

    def test_skipped_question_has_no_recorded_time(self):
        self.record.mark_started()
        self.record.mark_skipped()

        payload = self.record.to_payload()

        self.assertEqual(payload["status"], "skipped")
        self.assertIsNone(payload["time_seconds"])

    def test_lost_question_can_record_actual_solve_time(self):
        self.record.mark_started()
        self.record.mark_lost(18.75)

        payload = self.record.to_payload()
        self.assertEqual(payload["status"], "lost")
        self.assertEqual(payload["time_seconds"], 18.75)

    def test_lost_question_defaults_to_none_when_no_time_given(self):
        self.record.mark_started()
        self.record.mark_lost()

        payload = self.record.to_payload()
        self.assertEqual(payload["status"], "lost")
        self.assertIsNone(payload["time_seconds"])

    def test_save_session_locally_writes_competition_json_with_uid(self):
        from unittest.mock import patch
        from api.participants import save_session_locally

        payload = {
            "uid": "UID-123",
            "mode": "competition",
            "task01": 11.2,
        }
        with patch("api.participants.save_backup") as mock_save:
            filename = save_session_locally(payload)

        self.assertTrue(filename.startswith("competition_UID-123_"))
        self.assertTrue(filename.endswith(".json"))
        mock_save.assert_called_once_with(filename, payload)


if __name__ == "__main__":
    unittest.main()
