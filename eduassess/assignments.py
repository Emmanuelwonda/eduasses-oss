"""Assignment helpers (v1.8): lateness and component scaling.

Framework-free so the Django layer, CLI and tests share one rule:
a submission is late only when it was actually submitted after the
due moment (exactly on time is not late, and an unsubmitted row is
never "late" -- it is missing, which is a different fact).
"""
from __future__ import annotations


def submission_is_late(submitted_at, due_at) -> bool:
    """True only for a real submission after the due moment."""
    if submitted_at is None or due_at is None:
        return False
    return submitted_at > due_at


def scale_to_max(score: float, score_max: float, target_max: float) -> float:
    """``score``/``score_max`` expressed out of ``target_max`` (2dp)."""
    if score_max <= 0 or target_max <= 0:
        raise ValueError("maximum marks must be positive")
    if not 0 <= score <= score_max:
        raise ValueError("score must be between 0 and its maximum")
    return round(score / score_max * target_max, 2)
