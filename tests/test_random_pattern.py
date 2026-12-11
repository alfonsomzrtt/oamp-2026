import random
import unittest

import numpy as np

from core.detection import classify_face
from core.random_pattern import (
    FaceClass,
    Pattern,
    _crossings,
    pattern_from_detection_ids,
    random_session,
    render_pattern,
)


_DIAGONALS = {
    FaceClass.RED_TOP_LEFT,
    FaceClass.RED_TOP_RIGHT,
    FaceClass.RED_BOTTOM_LEFT,
    FaceClass.RED_BOTTOM_RIGHT,
}


class RandomPatternTests(unittest.TestCase):
    def test_answers_follow_detector_column_order(self):
        pattern = Pattern(
            1,
            (FaceClass.RED, FaceClass.RED, FaceClass.WHITE, FaceClass.RED),
            "P1-R-R-W-R",
        )

        self.assertEqual(pattern.detection_design, (1, 2, 1, 1))

        fixed_pattern = pattern_from_detection_ids(1, pattern.detection_design)
        self.assertEqual(fixed_pattern.cells, pattern.cells)
        self.assertEqual(fixed_pattern.pattern_id, "P1-R-R-W-R")

    def test_session_follows_level_rules_and_has_no_duplicate_grids(self):
        patterns = random_session(random.Random(17))

        self.assertEqual([pattern.level for pattern in patterns], list(range(1, 9)))
        self.assertEqual(len({pattern.cells for pattern in patterns}), 8)

        expected_diagonals = (0, 1, 1, 1, 2, 3, 4, 4)
        for pattern, diagonal_count in zip(patterns, expected_diagonals):
            codes = pattern.pattern_id.split("-")
            self.assertEqual(codes[0], f"P{pattern.level}")
            self.assertTrue(set(codes[1:]).issubset({"R", "W", "TL", "TR", "BL", "BR"}))
            self.assertEqual(sum(face in _DIAGONALS for face in pattern.cells), diagonal_count)
            if pattern.level in (1, 7, 8):
                self.assertGreater(len(set(pattern.cells)), 1)
            if pattern.level in (2, 3, 4):
                self.assertEqual(_crossings(pattern.cells), pattern.level - 2)

    def test_rendered_faces_match_camera_classifier_ids(self):
        expected_ids = {
            FaceClass.RED: 1,
            FaceClass.WHITE: 2,
            FaceClass.RED_TOP_RIGHT: 3,
            FaceClass.RED_BOTTOM_RIGHT: 4,
            FaceClass.RED_BOTTOM_LEFT: 5,
            FaceClass.RED_TOP_LEFT: 6,
        }

        for face, expected_id in expected_ids.items():
            image = render_pattern(Pattern(1, (face, face, face, face), "test"), 400)
            for row in range(2):
                for column in range(2):
                    left = column * 200 + 10
                    top = row * 200 + 10
                    crop = image.crop((left, top, left + 180, top + 180))
                    gray = np.asarray(crop.convert("L"))
                    thresholded = np.where(gray > 175, 255, 0).astype(np.uint8)
                    actual_id = classify_face(
                        thresholded,
                        0,
                        0,
                        thresholded.shape[1],
                        thresholded.shape[0],
                    )
                    self.assertEqual(actual_id, expected_id, face.name)

    def test_renderer_does_not_draw_grid_or_border_lines(self):
        image = render_pattern(
            Pattern(1, (FaceClass.RED, FaceClass.RED, FaceClass.RED, FaceClass.RED), "test"),
            400,
        )

        self.assertTrue(np.all(np.asarray(image) == (255, 0, 0)))


if __name__ == "__main__":
    unittest.main()
