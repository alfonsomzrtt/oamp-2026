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


if __name__ == "__main__":
    unittest.main()
