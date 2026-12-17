"""Learning-objective mastery from linked evidence (v1.8).

Mastery is computed only from evidence a teacher actually linked to
an objective (quiz questions, graded assignments, recorded scores).
Every result carries its denominators -- evidence count, marks
earned and marks possible -- and below a minimum-evidence rule the
result is labelled ``insufficient_evidence`` with ``percent=None``:
a percentage is never invented from one data point.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

DEFAULT_MIN_EVIDENCE = 3
MASTERY_STATUSES = ("insufficient_evidence", "beginning", "developing",
                    "secure")


@dataclass(frozen=True)
class Evidence:
    """One linked observation: ``earned`` out of ``possible`` marks."""

    earned: float
    possible: float
    weight: float = 1.0
    source: str = ""  # e.g. "quiz", "assignment", "score"


@dataclass(frozen=True)
class MasteryResult:
    status: str                 # one of MASTERY_STATUSES
    percent: float | None       # None when evidence is insufficient
    evidence_count: int
    min_evidence: int
    earned: float               # weighted marks earned (denominator pair)
    possible: float             # weighted marks possible

    @property
    def label(self) -> str:
        if self.status == "insufficient_evidence":
            return (
                f"Insufficient evidence "
                f"({self.evidence_count}/{self.min_evidence})"
            )
        return (
            f"{self.percent:g}% ({self.status}, "
            f"{self.evidence_count} evidence)"
        )


def compute_mastery(evidence, min_evidence: int = DEFAULT_MIN_EVIDENCE,
                    developing_from: float = 50.0,
                    secure_from: float = 75.0) -> MasteryResult:
    """Weighted mastery percent with an honest insufficient state.

    Invalid evidence (negative marks, earned above possible,
    non-positive possible/weight) raises ``ValueError`` rather than
    being dropped silently. Thresholds are school-configurable
    examples, not national standards.
    """
    if min_evidence < 1:
        raise ValueError("min_evidence must be at least 1")
    if not 0 <= developing_from < secure_from <= 100:
        raise ValueError(
            "thresholds must satisfy 0 <= developing < secure <= 100"
        )
    items = list(evidence or ())
    earned = 0.0
    possible = 0.0
    for item in items:
        for value, name in ((item.earned, "earned"),
                            (item.possible, "possible"),
                            (item.weight, "weight")):
            if not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError(f"evidence {name} must be a number")
        if item.possible <= 0:
            raise ValueError("evidence possible marks must be positive")
        if item.weight <= 0:
            raise ValueError("evidence weight must be positive")
        if not 0 <= item.earned <= item.possible:
            raise ValueError(
                "evidence earned marks must be between 0 and possible"
            )
        earned += item.earned * item.weight
        possible += item.possible * item.weight
    earned = round(earned, 2)
    possible = round(possible, 2)
    if len(items) < min_evidence or possible <= 0:
        return MasteryResult(
            status="insufficient_evidence",
            percent=None,
            evidence_count=len(items),
            min_evidence=min_evidence,
            earned=earned,
            possible=possible,
        )
    percent = round(earned / possible * 100.0, 2)
    if percent >= secure_from:
        status = "secure"
    elif percent >= developing_from:
        status = "developing"
    else:
        status = "beginning"
    return MasteryResult(
        status=status,
        percent=percent,
        evidence_count=len(items),
        min_evidence=min_evidence,
        earned=earned,
        possible=possible,
    )
