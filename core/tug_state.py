"""
core/tug_state.py - pure tug-of-war state and pull calculations.

No GUI, camera, networking, or I/O.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from config import TUG_MAX_POSITION, TUG_PULL_STEP


@dataclass(frozen=True)
class TugPullResult:
    old_position: float
    new_position: float
    winner: int | None
    changed: bool


@dataclass
class TugState:
    position: float = 0.0
    pull_step: float = TUG_PULL_STEP
    max_position: float = TUG_MAX_POSITION

    def __post_init__(self) -> None:
        self.position = self._clamp(float(self.position))
        self.pull_step = abs(float(self.pull_step))
        self.max_position = abs(float(self.max_position))

        if self.pull_step <= 0:
            raise ValueError("pull_step must be greater than 0")
        if self.max_position <= 0:
            raise ValueError("max_position must be greater than 0")

    def _clamp(self, position: float) -> float:
        if not math.isfinite(position):
            raise ValueError("position must be a finite number")
        return max(-self.max_position, min(self.max_position, position))

    @property
    def winner(self) -> int | None:
        if self.position >= self.max_position:
            return 1
        if self.position <= -self.max_position:
            return 2
        return None

    def apply_pull(self, player_num: int) -> TugPullResult:
        """Apply one constant pull for player 1 or 2."""
        if player_num not in (1, 2):
            raise ValueError("player_num must be 1 or 2")
        if self.winner is not None:
            return TugPullResult(
                old_position=self.position,
                new_position=self.position,
                winner=self.winner,
                changed=False,
            )

        old_position = self.position
        direction = 1 if player_num == 1 else -1
        self.position = self._clamp(old_position + direction * self.pull_step)

        return TugPullResult(
            old_position=old_position,
            new_position=self.position,
            winner=self.winner,
            changed=self.position != old_position,
        )

    def set_position(self, position: float) -> TugPullResult:
        """Synchronize a position received from multiplayer."""
        old_position = self.position
        self.position = self._clamp(float(position))
        return TugPullResult(
            old_position=old_position,
            new_position=self.position,
            winner=self.winner,
            changed=self.position != old_position,
        )

    def reset(self) -> None:
        self.position = 0.0


def tug_marker_x(
    position: float,
    left: float,
    right: float,
    max_position: float = TUG_MAX_POSITION,
) -> float:
    """Map normalized tug position to a canvas X coordinate."""
    clamped = max(-abs(max_position), min(abs(max_position), position))
    normalized = (clamped / abs(max_position) + 1.0) / 2.0
    return left + normalized * (right - left)


def ease_tug_position(old_position: float, new_position: float, progress: float) -> float:
    """Ease one tug marker position for UI animation."""
    progress = max(0.0, min(1.0, progress))
    eased = 1 - (1 - progress) ** 3
    return old_position + (new_position - old_position) * eased


TUG_SCORE_OFFSET = 50000
TUG_SCORE_MIN = TUG_SCORE_OFFSET - 100
TUG_SCORE_MAX = TUG_SCORE_OFFSET + 100


def encode_tug_score(position: float) -> int:
    """Encode a tug position in the server-relayed blocks_hit field."""
    clamped = max(-1.0, min(1.0, float(position)))
    return TUG_SCORE_OFFSET + round(clamped * 100)


def decode_tug_score(value: int) -> float | None:
    """Decode blocks_hit only when it matches the tug packet range."""
    if not TUG_SCORE_MIN <= value <= TUG_SCORE_MAX:
        return None
    return (value - TUG_SCORE_OFFSET) / 100.0
