"""Generate and render randomized 2x2 red-and-white block patterns."""

from __future__ import annotations

import itertools
import random
from dataclasses import dataclass
from enum import IntEnum
from typing import Mapping, Sequence

from PIL import Image, ImageDraw


class FaceClass(IntEnum):
    """Ultralytics class indices for the six annotated block faces."""

    RED_BOTTOM_RIGHT = 0
    RED_BOTTOM_LEFT = 1
    RED_TOP_RIGHT = 2
    RED_TOP_LEFT = 3
    RED = 4
    WHITE = 5


_SOLIDS = (FaceClass.RED, FaceClass.WHITE)
_DIAGONALS = (
    FaceClass.RED_TOP_LEFT,
    FaceClass.RED_TOP_RIGHT,
    FaceClass.RED_BOTTOM_LEFT,
    FaceClass.RED_BOTTOM_RIGHT,
)
DEUCE_PATTERN_LEVEL = 11
_DIAGONALS_PER_LEVEL = (0, 1, 1, 1, 2, 3, 4, 4)
_DETECTION_IDS = {
    FaceClass.RED: 1,
    FaceClass.WHITE: 2,
    FaceClass.RED_TOP_RIGHT: 3,
    FaceClass.RED_BOTTOM_RIGHT: 4,
    FaceClass.RED_BOTTOM_LEFT: 5,
    FaceClass.RED_TOP_LEFT: 6,
}
_FACE_BY_DETECTION_ID = {value: key for key, value in _DETECTION_IDS.items()}
_DETECTOR_CELL_ORDER = (0, 2, 1, 3)
_CODES = {
    FaceClass.RED: "R",
    FaceClass.WHITE: "W",
    FaceClass.RED_TOP_LEFT: "TL",
    FaceClass.RED_TOP_RIGHT: "TR",
    FaceClass.RED_BOTTOM_LEFT: "BL",
    FaceClass.RED_BOTTOM_RIGHT: "BR",
}
_RED_EDGES = {
    FaceClass.RED_TOP_LEFT: frozenset(("top", "left")),
    FaceClass.RED_TOP_RIGHT: frozenset(("top", "right")),
    FaceClass.RED_BOTTOM_LEFT: frozenset(("bottom", "left")),
    FaceClass.RED_BOTTOM_RIGHT: frozenset(("bottom", "right")),
}
_ADJACENT_EDGES = (
    ((2, "bottom", "top"), (1, "right", "left")),
    ((3, "bottom", "top"), (0, "left", "right")),
    ((0, "top", "bottom"), (3, "right", "left")),
    ((1, "top", "bottom"), (2, "left", "right")),
)


@dataclass(frozen=True)
class Pattern:
    level: int
    cells: tuple[FaceClass, FaceClass, FaceClass, FaceClass]
    pattern_id: str

    @property
    def detection_design(self) -> tuple[int, int, int, int]:
        return tuple(_DETECTION_IDS[self.cells[index]] for index in _DETECTOR_CELL_ORDER)


def pattern_from_detection_ids(
    level: int,
    detection_ids: Sequence[int],
    pattern_id: str | None = None,
) -> Pattern:
    if len(detection_ids) != 4:
        raise ValueError("A 2x2 pattern must contain exactly four faces.")
    try:
        detector_order = tuple(
            _FACE_BY_DETECTION_ID[face_id] for face_id in detection_ids
        )
    except KeyError as exc:
        raise ValueError(f"Unknown detection face id: {exc.args[0]}") from exc
    cells = tuple(detector_order[index] for index in _DETECTOR_CELL_ORDER)
    return _make_pattern(level, cells, pattern_id)


def _validate_level(level: int) -> None:
    if not 1 <= level <= len(_DIAGONALS_PER_LEVEL):
        raise ValueError("Level must be between 1 and 8.")


def _make_pattern(
    level: int,
    cells: Sequence[FaceClass],
    pattern_id: str | None = None,
) -> Pattern:
    _validate_level(level)
    if len(cells) != 4:
        raise ValueError("A 2x2 pattern must contain exactly four faces.")
    normalized = tuple(FaceClass(cell) for cell in cells)
    if pattern_id is None:
        codes = "-".join(_CODES[cell] for cell in normalized)
        pattern_id = f"P{level}-{codes}"
    return Pattern(level, normalized, pattern_id)


def _edge_is_red(face: FaceClass, edge: str) -> bool:
    if face == FaceClass.RED:
        return True
    if face == FaceClass.WHITE:
        return False
    return edge in _RED_EDGES[face]


def _crossings(cells: Sequence[FaceClass]) -> int:
    diagonal_index = next(
        index for index, face in enumerate(cells) if face in _DIAGONALS
    )
    diagonal = cells[diagonal_index]
    return sum(
        _edge_is_red(diagonal, diagonal_edge)
        == _edge_is_red(cells[neighbor], neighbor_edge)
        for neighbor, diagonal_edge, neighbor_edge
        in _ADJACENT_EDGES[diagonal_index]
    )


def _fits_level(level: int, cells: Sequence[FaceClass]) -> bool:
    diagonal_count = sum(face in _DIAGONALS for face in cells)
    if diagonal_count != _DIAGONALS_PER_LEVEL[level - 1]:
        return False
    if level in (1, 7, 8):
        return len(set(cells)) > 1
    if level in (2, 3, 4):
        return _crossings(cells) == level - 2
    return True


def _valid_grids(level: int) -> list[tuple[FaceClass, FaceClass, FaceClass, FaceClass]]:
    _validate_level(level)
    diagonal_count = _DIAGONALS_PER_LEVEL[level - 1]
    grids = []
    for slots in itertools.combinations(range(4), diagonal_count):
        choices = [
            _DIAGONALS if index in slots else _SOLIDS
            for index in range(4)
        ]
        grids.extend(
            cells
            for cells in itertools.product(*choices)
            if _fits_level(level, cells)
        )
    return grids


def random_grid_for_level(
    level: int,
    rng: random.Random,
) -> tuple[FaceClass, FaceClass, FaceClass, FaceClass]:
    candidates = _valid_grids(level)
    if not candidates:
        raise RuntimeError(f"No valid patterns exist for level {level}.")
    return rng.choice(candidates)


def _valid_deuce_grids() -> list[tuple[FaceClass, FaceClass, FaceClass, FaceClass]]:
    """Return deuce grids: four diagonal tiles, one of each orientation.

    This creates a distinct tie-break pattern: every tile is diagonal and all
    four diagonal orientations (TL, TR, BL, BR) must appear exactly once.
    """
    return list(itertools.permutations(_DIAGONALS))


def random_deuce_pattern(
    rng: random.Random | None = None,
    excluded_patterns: Sequence[Pattern] = (),
) -> Pattern:
    """Create the special pattern reserved for the final double-point round.

    Deuce patterns are identified as level 11 and use a stricter rule than
    regular levels: all four cells are diagonal faces, with each orientation
    appearing once. Grids already used in the match are excluded.
    """
    rng = rng or random.Random()
    excluded = {pattern.cells for pattern in excluded_patterns}
    candidates = [cells for cells in _valid_deuce_grids() if cells not in excluded]
    if not candidates:
        raise RuntimeError("No unused deuce patterns remain for this match.")
    cells = rng.choice(candidates)
    codes = "-".join(_CODES[cell] for cell in cells)
    return Pattern(DEUCE_PATTERN_LEVEL, cells, f"DEUCE-{codes}")


def random_session(
    rng: random.Random | None = None,
    fixed_patterns: Mapping[int, Pattern] | None = None,
) -> list[Pattern]:
    """Create eight level-ordered patterns without repeating a grid."""
    rng = rng or random.Random()
    fixed = dict(fixed_patterns or {})
    for level, pattern in fixed.items():
        _validate_level(level)
        if pattern.level != level:
            raise ValueError("A fixed pattern must match its configured level.")

    seen: set[tuple[FaceClass, FaceClass, FaceClass, FaceClass]] = set()
    for pattern in fixed.values():
        if pattern.cells in seen:
            raise ValueError("Fixed patterns in a session must be unique.")
        seen.add(pattern.cells)

    patterns = []
    for level in range(1, len(_DIAGONALS_PER_LEVEL) + 1):
        if level in fixed:
            patterns.append(fixed[level])
            continue
        candidates = [cells for cells in _valid_grids(level) if cells not in seen]
        if not candidates:
            raise RuntimeError(f"No unused valid patterns remain for level {level}.")
        cells = rng.choice(candidates)
        seen.add(cells)
        patterns.append(_make_pattern(level, cells))
    return patterns


def render_pattern(pattern: Pattern, size: int = 1500) -> Image.Image:
    """Render a pattern as a square RGB image matching the detector's face classes."""
    if size < 16:
        raise ValueError("Rendered pattern size must be at least 16 pixels.")

    image = Image.new("RGB", (size, size), "white")
    draw = ImageDraw.Draw(image)
    half = size // 2
    red = (255, 0, 0)

    for index, face in enumerate(pattern.cells):
        column, row = index % 2, index // 2
        left, top = column * half, row * half
        right = (column + 1) * half - 1 if column == 0 else size - 1
        bottom = (row + 1) * half - 1 if row == 0 else size - 1

        if face == FaceClass.RED:
            draw.rectangle((left, top, right, bottom), fill=red)
        elif face in _DIAGONALS:
            red_triangles = {
                FaceClass.RED_TOP_LEFT: ((left, top), (right, top), (left, bottom)),
                FaceClass.RED_TOP_RIGHT: ((left, top), (right, top), (right, bottom)),
                FaceClass.RED_BOTTOM_LEFT: ((left, top), (left, bottom), (right, bottom)),
                FaceClass.RED_BOTTOM_RIGHT: ((right, top), (right, bottom), (left, bottom)),
            }
            draw.polygon(red_triangles[face], fill=red)

    return image
