"""Core data models for EduAssess OSS.

Clean-room, framework-light dataclasses. No student data is bundled with
this package; every object here is created by the host application.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class GradeBand:
    """One grade band, e.g. GradeBand("A", 70, 100).

    Bands are configured by each school. This package makes no claim that
    any example band matches a national examination body's scale.
    """

    label: str
    minimum: float
    maximum: float

    def __post_init__(self) -> None:
        if not self.label.strip():
            raise ValueError("grade band label must not be empty")
        if self.minimum > self.maximum:
            raise ValueError("grade band minimum exceeds maximum")
        if self.minimum < 0 or self.maximum > 100:
            raise ValueError("grade band bounds must be within 0..100")

    def contains(self, score: float) -> bool:
        return self.minimum <= score <= self.maximum


# Example only -- schools must verify and configure their own bands.
EXAMPLE_BANDS: tuple[GradeBand, ...] = (
    GradeBand("A", 70, 100),
    GradeBand("B", 60, 69.99),
    GradeBand("C", 50, 59.99),
    GradeBand("D", 45, 49.99),
    GradeBand("E", 40, 44.99),
    GradeBand("F", 0, 39.99),
)


@dataclass(frozen=True)
class GradingConfig:
    """Configurable continuous-assessment (CA) and exam weighting."""

    ca_weight: float = 40.0
    exam_weight: float = 60.0
    bands: tuple[GradeBand, ...] = EXAMPLE_BANDS

    def __post_init__(self) -> None:
        if self.ca_weight < 0 or self.exam_weight < 0:
            raise ValueError("weights must not be negative")
        if abs((self.ca_weight + self.exam_weight) - 100.0) > 1e-9:
            raise ValueError("ca_weight + exam_weight must equal 100")
        if not self.bands:
            raise ValueError("at least one grade band is required")
        ordered = sorted(self.bands, key=lambda b: b.minimum)
        for prev, nxt in zip(ordered, ordered[1:]):
            if nxt.minimum <= prev.maximum and nxt.minimum - prev.maximum > 0.011:
                raise ValueError("grade bands overlap")


@dataclass(frozen=True)
class SubjectScore:
    subject: str
    ca_score: float  # raw CA mark, 0..ca_max
    exam_score: float  # raw exam mark, 0..exam_max
    ca_max: float = 40.0
    exam_max: float = 60.0
    # Added in 1.5.0, keyword-only so existing positional
    # construction is unchanged. ``component_scores`` carries recorded
    # CA component marks as ((component name, score), ...) when the
    # score came from component entry/CSV columns; ``ca_score`` then
    # holds the derived CA total (see eduassess.components for the
    # derivation and precedence rules). ``credit_units`` is the
    # subject's tertiary credit units, or None (no GPA contribution).
    component_scores: tuple[tuple[str, float], ...] = field(
        default=(), kw_only=True
    )
    credit_units: float | None = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        if not self.subject.strip():
            raise ValueError("subject must not be empty")
        if self.ca_max <= 0 or self.exam_max <= 0:
            raise ValueError("score maximums must be positive")
        if not 0 <= self.ca_score <= self.ca_max:
            raise ValueError(f"ca_score out of range for {self.subject}")
        if not 0 <= self.exam_score <= self.exam_max:
            raise ValueError(f"exam_score out of range for {self.subject}")
        seen = set()
        for name, score in self.component_scores:
            if not str(name or "").strip():
                raise ValueError("component names must not be empty")
            if name in seen:
                raise ValueError(f"duplicate component score {name!r}")
            seen.add(name)
            if isinstance(score, bool) or not isinstance(
                score, (int, float)
            ) or score < 0:
                raise ValueError(
                    f"component score for {name!r} must be a number >= 0"
                )
        if self.credit_units is not None and (
            isinstance(self.credit_units, bool)
            or not isinstance(self.credit_units, (int, float))
            or self.credit_units <= 0
        ):
            raise ValueError("credit_units must be positive or None")


@dataclass
class Student:
    student_id: str
    name: str
    class_name: str = ""
    scores: list[SubjectScore] = field(default_factory=list)
    # Keyword-only so existing positional construction is unchanged. The
    # same student_id in a different term/session is a separate record.
    term: str = field(default="", kw_only=True)
    session: str = field(default="", kw_only=True)

    def __post_init__(self) -> None:
        if not self.student_id.strip() or not self.name.strip():
            raise ValueError("student_id and name are required")
