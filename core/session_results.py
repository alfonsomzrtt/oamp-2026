"""Per-question results captured during a single game session."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, TypedDict

from core.random_pattern import Pattern


QuestionStatus = Literal["not_started", "in_progress", "completed", "skipped", "lost"]


class QuestionResultPayload(TypedDict):
    level: int
    pattern_id: str
    cells: list[list[str]]
    status: QuestionStatus
    time_seconds: float | None


@dataclass
class SessionQuestionRecord:
    pattern: Pattern
    status: QuestionStatus = "not_started"
    time_seconds: float | None = None

    def mark_started(self) -> None:
        self.status = "in_progress"

    def mark_completed(self, time_seconds: float) -> None:
        self.status = "completed"
        self.time_seconds = time_seconds

    def mark_skipped(self) -> None:
        self.status = "skipped"
        self.time_seconds = None

    def mark_lost(self, time_seconds: float | None = None) -> None:
        """Record a competition round lost to the opponent, optionally with solve time."""
        self.status = "lost"
        self.time_seconds = time_seconds

    def to_payload(self) -> QuestionResultPayload:
        cells = self.pattern.cells
        return {
            "level": self.pattern.level,
            "pattern_id": self.pattern.pattern_id,
            "cells": [
                [cells[0].name.lower(), cells[1].name.lower()],
                [cells[2].name.lower(), cells[3].name.lower()],
            ],
            "status": self.status,
            "time_seconds": self.time_seconds,
        }
