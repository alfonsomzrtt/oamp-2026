"""Pure training-mode progress, personal-best, badge, and cross-session trend helpers."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal


BadgeColorKey = Literal["success", "gold", "accent"]


@dataclass(frozen=True)
class SessionTrendPoint:
    timestamp: int
    total_time: float
    average_time: float
    completed_levels: int
    is_current: bool = False


@dataclass(frozen=True)
class TrainingBadge:
    icon: str
    title: str
    color_key: BadgeColorKey


@dataclass(frozen=True)
class TrainingSummary:
    total_sessions: int
    current_average: float
    current_total: float
    completed_levels: int
    max_combo: int
    is_first_session: bool
    is_personal_best: bool
    previous_best_average: float | None
    previous_average: float | None
    delta_vs_previous: float | None
    delta_pct_vs_previous: float | None
    trend_points: list[SessionTrendPoint]
    badges: list[TrainingBadge]


def _extract_session_metrics(data: dict) -> tuple[float, float, int] | None:
    """Return (total_time, average_time, completed_levels) from a saved session JSON."""
    insights = data.get("session_insights")
    if isinstance(insights, dict):
        try:
            avg = float(insights.get("average_time", 0.0) or 0.0)
            total = float(insights.get("total_time", 0.0) or 0.0)
            completed = int(insights.get("completed_levels", 0) or 0)
            if avg > 0:
                return total, avg, completed
        except (TypeError, ValueError):
            pass

    task_times: list[float] = []
    for idx in range(1, 9):
        val = data.get(f"task{idx:02d}")
        if val is None:
            continue
        try:
            t = float(val)
        except (TypeError, ValueError):
            continue
        if t > 0:
            task_times.append(t)

    try:
        task_avg = float(data.get("task_avg", 0.0) or 0.0)
    except (TypeError, ValueError):
        task_avg = 0.0

    if task_avg <= 0 and task_times:
        task_avg = sum(task_times) / len(task_times)
    if task_avg <= 0:
        return None

    total_time = sum(task_times) if task_times else task_avg * len(task_times)
    return float(total_time), float(task_avg), len(task_times)


def load_participant_training_history(
    results_dir: Path,
    uid: str,
    nick_name: str,
    exclude_timestamp: int | None = None,
) -> list[SessionTrendPoint]:
    """Load historical training sessions for the participant, sorted oldest-first."""
    uid_clean = (uid or "").strip()
    nick_clean = (nick_name or "").strip().lower()
    if not uid_clean and not nick_clean:
        return []
    if not results_dir.is_dir():
        return []

    points: list[SessionTrendPoint] = []
    for path in results_dir.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        if data.get("mode") != "training":
            continue

        if uid_clean:
            if str(data.get("uid", "")).strip() != uid_clean:
                continue
        else:
            if str(data.get("nick_name", "")).strip().lower() != nick_clean:
                continue

        try:
            client_ts = int(data.get("client_ts", 0) or 0)
        except (TypeError, ValueError):
            client_ts = 0
        if exclude_timestamp is not None and client_ts == exclude_timestamp:
            continue

        metrics = _extract_session_metrics(data)
        if metrics is None:
            continue
        total_time, avg_time, completed_levels = metrics
        points.append(
            SessionTrendPoint(
                timestamp=client_ts,
                total_time=total_time,
                average_time=avg_time,
                completed_levels=completed_levels,
                is_current=False,
            )
        )

    points.sort(key=lambda item: item.timestamp)
    return points


def build_training_summary(
    times: list[float],
    max_combo: int,
    history: list[SessionTrendPoint],
    current_ts: int,
    max_points: int = 7,
) -> TrainingSummary:
    """Compute self-accomplishment summary, trend points, and up to 3 micro-badges."""
    valid_times = [float(t) for t in times if t > 0]
    current_total = float(sum(times))
    completed_levels = len(valid_times)
    current_average = float(sum(valid_times) / completed_levels) if valid_times else 0.0

    is_first_session = len(history) == 0
    previous_average = history[-1].average_time if history else None
    previous_best_average = (
        min(point.average_time for point in history) if history else None
    )
    is_personal_best = bool(
        valid_times
        and previous_best_average is not None
        and current_average < previous_best_average
    )
    delta_vs_previous = (
        (current_average - previous_average)
        if (valid_times and previous_average is not None)
        else None
    )
    delta_pct_vs_previous = (
        ((delta_vs_previous / previous_average) * 100.0)
        if (delta_vs_previous is not None and previous_average and previous_average > 0)
        else None
    )

    trend_limit = max(1, max_points)
    trend_points = list(history[-(trend_limit - 1):]) if trend_limit > 1 else []
    if valid_times:
        trend_points.append(
            SessionTrendPoint(
                timestamp=current_ts,
                total_time=current_total,
                average_time=current_average,
                completed_levels=completed_levels,
                is_current=True,
            )
        )

    badges: list[TrainingBadge] = []
    if is_personal_best:
        badges.append(TrainingBadge("🏆", "Rekor Baru", "gold"))
    if completed_levels >= 8 and max_combo >= 8:
        badges.append(TrainingBadge("🔥", "8× Sapu Bersih", "gold"))
    elif completed_levels >= 8:
        badges.append(TrainingBadge("✨", "Tanpa Lewati", "success"))
    if valid_times and min(valid_times) < 10.0:
        badges.append(TrainingBadge("⚡", "Tangan Kilat", "accent"))
    if len(valid_times) >= 4 and (max(valid_times) - min(valid_times)) <= 6.0:
        badges.append(TrainingBadge("🎯", "Ritme Stabil", "success"))

    return TrainingSummary(
        total_sessions=len(history) + (1 if valid_times else 0),
        current_average=current_average,
        current_total=current_total,
        completed_levels=completed_levels,
        max_combo=max_combo,
        is_first_session=is_first_session,
        is_personal_best=is_personal_best,
        previous_best_average=previous_best_average,
        previous_average=previous_average,
        delta_vs_previous=delta_vs_previous,
        delta_pct_vs_previous=delta_pct_vs_previous,
        trend_points=trend_points,
        badges=badges[:3],
    )
