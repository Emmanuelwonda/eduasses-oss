"""What-if simulation of grade boundaries and CA/exam weights.

Pure functions: a simulation recomputes distributions and pass rates
from the numbers given and writes nothing, so a school can preview a
boundary or weighting change before adopting it. Nothing here
changes stored results, and no example band or weight is presented as
any examination body's scale -- bands and weights are the school's
own configuration, validated and echoed back in the result.

Pass definition: when ``pass_mark`` is given, a total passes iff it
is ``>= pass_mark``. Otherwise a total passes iff its grade is not
the lowest band (by minimum) of the band set being applied -- so the
current and proposed pass thresholds can differ when the band sets
differ. Pass rates are percentages (0..100), rounded to two decimals;
``pass_rate_delta`` is proposed minus current, in percentage points.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from .models import GradeBand, GradingConfig


@dataclass(frozen=True)
class AssessmentWeights:
    """CA/exam weights as percentages; they must sum to 100."""

    ca_weight: float
    exam_weight: float

    def __post_init__(self) -> None:
        for label in ("ca_weight", "exam_weight"):
            value = getattr(self, label)
            if isinstance(value, bool) or not isinstance(value, (int, float)) \
                    or not math.isfinite(float(value)):
                raise ValueError(f"{label} must be a finite number")
            if not 0.0 <= float(value) <= 100.0:
                raise ValueError(f"{label} must be within 0..100")
            object.__setattr__(self, label, float(value))
        if abs((self.ca_weight + self.exam_weight) - 100.0) > 1e-9:
            raise ValueError("ca_weight + exam_weight must equal 100")

    def to_dict(self) -> dict:
        return {"ca_weight": self.ca_weight, "exam_weight": self.exam_weight}


@dataclass(frozen=True)
class SimulationResult:
    """Outcome of a boundary or weight simulation.

    Distributions map grade label -> student count, ordered from the
    highest band to the lowest, and include zero counts so current
    and proposed shapes are directly comparable. ``changed_count``
    is how many students' grade *label* differs between current and
    proposed. ``current_totals``/``proposed_totals`` are the totals
    each side was graded on (identical for a boundary simulation).
    Means are 0.0 when there are no students.
    """

    total_students: int
    current_distribution: dict[str, int]
    proposed_distribution: dict[str, int]
    current_pass_count: int
    proposed_pass_count: int
    current_pass_rate: float
    proposed_pass_rate: float
    pass_rate_delta: float
    changed_count: int
    pass_mark: float | None = None
    current_mean: float = 0.0
    proposed_mean: float = 0.0
    current_totals: tuple[float, ...] = field(default_factory=tuple)
    proposed_totals: tuple[float, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict:
        return {
            "total_students": self.total_students,
            "current_distribution": dict(self.current_distribution),
            "proposed_distribution": dict(self.proposed_distribution),
            "current_pass_count": self.current_pass_count,
            "proposed_pass_count": self.proposed_pass_count,
            "current_pass_rate": self.current_pass_rate,
            "proposed_pass_rate": self.proposed_pass_rate,
            "pass_rate_delta": self.pass_rate_delta,
            "changed_count": self.changed_count,
            "pass_mark": self.pass_mark,
            "current_mean": self.current_mean,
            "proposed_mean": self.proposed_mean,
            "current_totals": list(self.current_totals),
            "proposed_totals": list(self.proposed_totals),
        }


def _number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a number, got {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{label} must be finite, got {value!r}")
    return number


def _coerce_bands(bands, label: str) -> tuple[GradeBand, ...]:
    """Validate bands; return them highest-minimum first.

    Each band is a :class:`~eduassess.models.GradeBand`, a dict with
    ``label``/``minimum``/``maximum`` (``min``/``max`` also accepted)
    or a ``(label, minimum, maximum)`` tuple. At least two bands are
    required, labels must be unique, bounds must lie in 0..100
    (enforced by ``GradeBand``) and bands must not overlap. Gaps are
    allowed here but a total falling in a gap raises when graded.
    """
    if bands is None or isinstance(bands, (str, bytes, Mapping)) \
            or not isinstance(bands, Iterable):
        raise TypeError(f"{label} must be an iterable of grade bands")
    coerced: list[GradeBand] = []
    for band in bands:
        if isinstance(band, GradeBand):
            coerced.append(band)
        elif isinstance(band, Mapping):
            try:
                coerced.append(GradeBand(
                    str(band["label"]),
                    _number(band.get("minimum", band.get("min")),
                            f"{label} minimum"),
                    _number(band.get("maximum", band.get("max")),
                            f"{label} maximum"),
                ))
            except KeyError as exc:
                raise ValueError(
                    f"{label} dicts need label, minimum and maximum"
                ) from exc
        elif isinstance(band, (tuple, list)) and len(band) == 3:
            coerced.append(GradeBand(
                str(band[0]),
                _number(band[1], f"{label} minimum"),
                _number(band[2], f"{label} maximum"),
            ))
        else:
            raise TypeError(
                f"{label} items must be GradeBand, dicts or "
                "(label, minimum, maximum) tuples"
            )
    if len(coerced) < 2:
        raise ValueError(f"{label} must contain at least two grade bands")
    labels = [band.label for band in coerced]
    if len(set(labels)) != len(labels):
        raise ValueError(f"{label} contains duplicate grade labels")
    ordered = sorted(coerced, key=lambda b: b.minimum)
    for prev, nxt in zip(ordered, ordered[1:]):
        if nxt.minimum <= prev.maximum:
            raise ValueError(
                f"{label} bands overlap: {prev.label} "
                f"({prev.minimum}..{prev.maximum}) and {nxt.label} "
                f"({nxt.minimum}..{nxt.maximum})"
            )
    return tuple(reversed(ordered))


def _coerce_weights(weights, label: str) -> AssessmentWeights:
    """Accept AssessmentWeights, GradingConfig, a (ca, exam) pair, or
    a dict with ``ca_weight``/``exam_weight`` (``ca``/``exam`` too)."""
    if isinstance(weights, AssessmentWeights):
        return weights
    if isinstance(weights, GradingConfig):
        return AssessmentWeights(weights.ca_weight, weights.exam_weight)
    if isinstance(weights, Mapping):
        ca = weights.get("ca_weight", weights.get("ca"))
        exam = weights.get("exam_weight", weights.get("exam"))
        if ca is None or exam is None:
            raise ValueError(
                f"{label} dict needs ca_weight and exam_weight"
            )
        return AssessmentWeights(
            _number(ca, f"{label} ca_weight"),
            _number(exam, f"{label} exam_weight"),
        )
    if isinstance(weights, (tuple, list)) and len(weights) == 2:
        return AssessmentWeights(
            _number(weights[0], f"{label} ca_weight"),
            _number(weights[1], f"{label} exam_weight"),
        )
    raise TypeError(
        f"{label} must be AssessmentWeights, GradingConfig, a "
        "(ca_weight, exam_weight) pair or a dict"
    )


def _coerce_totals(totals, label: str = "totals") -> tuple[float, ...]:
    if totals is None or isinstance(totals, (str, bytes, Mapping)) \
            or not isinstance(totals, Iterable):
        raise TypeError(f"{label} must be an iterable of numbers")
    coerced = []
    for index, value in enumerate(totals):
        number = _number(value, f"{label}[{index}]")
        if not 0.0 <= number <= 100.0:
            raise ValueError(f"{label}[{index}] must be within 0..100")
        coerced.append(round(number, 2))
    return tuple(coerced)


def _grade(total: float, bands: tuple[GradeBand, ...], label: str) -> str:
    for band in bands:
        if band.contains(total):
            return band.label
    raise ValueError(
        f"no {label} grade band covers total {total}; check band "
        "configuration for gaps"
    )


def _pass_mark(pass_mark: object) -> float | None:
    if pass_mark is None:
        return None
    number = _number(pass_mark, "pass_mark")
    if not 0.0 <= number <= 100.0:
        raise ValueError("pass_mark must be within 0..100")
    return number


def _summarise(current_totals, proposed_totals,
               current_bands, proposed_bands, pass_mark) -> SimulationResult:
    def side(totals, bands, label):
        distribution = {band.label: 0 for band in bands}
        lowest_label = bands[-1].label  # bands are highest-first
        grades = []
        pass_count = 0
        for total in totals:
            grade = _grade(total, bands, label)
            grades.append(grade)
            distribution[grade] += 1
            passed = (total >= pass_mark if pass_mark is not None
                      else grade != lowest_label)
            pass_count += 1 if passed else 0
        rate = round(pass_count / len(totals) * 100.0, 2) if totals else 0.0
        mean = round(sum(totals) / len(totals), 2) if totals else 0.0
        return distribution, grades, pass_count, rate, mean

    cur_dist, cur_grades, cur_pass, cur_rate, cur_mean = side(
        current_totals, current_bands, "current")
    prop_dist, prop_grades, prop_pass, prop_rate, prop_mean = side(
        proposed_totals, proposed_bands, "proposed")
    return SimulationResult(
        total_students=len(current_totals),
        current_distribution=cur_dist,
        proposed_distribution=prop_dist,
        current_pass_count=cur_pass,
        proposed_pass_count=prop_pass,
        current_pass_rate=cur_rate,
        proposed_pass_rate=prop_rate,
        pass_rate_delta=round(prop_rate - cur_rate, 2),
        changed_count=sum(
            1 for a, b in zip(cur_grades, prop_grades) if a != b
        ),
        pass_mark=pass_mark,
        current_mean=cur_mean,
        proposed_mean=prop_mean,
        current_totals=tuple(current_totals),
        proposed_totals=tuple(proposed_totals),
    )


def simulate_grade_boundaries(totals, current_bands, proposed_bands,
                              pass_mark: float | None = None
                              ) -> SimulationResult:
    """Grade the same ``totals`` under current vs proposed bands.

    ``totals`` is an iterable of numbers in 0..100; bands accept the
    shapes in :func:`_coerce_bands` (e.g. ``EXAMPLE_BANDS``). Empty
    ``totals`` gives zero counts and 0.0 pass rates. A total no band
    covers raises ``ValueError``. Writes nothing.
    """
    coerced_totals = _coerce_totals(totals)
    return _summarise(
        coerced_totals, coerced_totals,
        _coerce_bands(current_bands, "current_bands"),
        _coerce_bands(proposed_bands, "proposed_bands"),
        _pass_mark(pass_mark),
    )


def simulate_weights(ca_scores, exam_scores, current_weights,
                     proposed_weights, bands,
                     pass_mark: float | None = None,
                     ca_max: float = 100.0, exam_max: float = 100.0
                     ) -> SimulationResult:
    """Recompute totals under current vs proposed CA/exam weights.

    ``ca_scores`` and ``exam_scores`` are parallel sequences of raw
    marks (same length, each within ``0..ca_max`` / ``0..exam_max``;
    the defaults treat scores as percentages). Each mark is
    normalised to a percentage of its maximum and combined with the
    weights, exactly as :func:`eduassess.gradebook.weighted_total`
    does, then graded under ``bands`` on both sides. Weights accept
    the shapes in :func:`_coerce_weights` and must sum to 100.
    Writes nothing.
    """
    for label, maximum in (("ca_max", ca_max), ("exam_max", exam_max)):
        if _number(maximum, label) <= 0:
            raise ValueError(f"{label} must be positive")
    ca = _coerce_raw_scores(ca_scores, "ca_scores", float(ca_max))
    exam = _coerce_raw_scores(exam_scores, "exam_scores", float(exam_max))
    if len(ca) != len(exam):
        raise ValueError(
            "ca_scores and exam_scores must have the same length "
            f"({len(ca)} != {len(exam)})"
        )
    current = _coerce_weights(current_weights, "current_weights")
    proposed = _coerce_weights(proposed_weights, "proposed_weights")
    coerced_bands = _coerce_bands(bands, "bands")

    def totals_for(weights: AssessmentWeights) -> tuple[float, ...]:
        return tuple(
            round(
                (ca_mark / float(ca_max) * 100.0) * weights.ca_weight / 100.0
                + (exam_mark / float(exam_max) * 100.0)
                * weights.exam_weight / 100.0,
                2,
            )
            for ca_mark, exam_mark in zip(ca, exam)
        )

    return _summarise(
        totals_for(current), totals_for(proposed),
        coerced_bands, coerced_bands, _pass_mark(pass_mark),
    )


def _coerce_raw_scores(scores, label: str, maximum: float) -> tuple[float, ...]:
    if scores is None or isinstance(scores, (str, bytes, Mapping)) \
            or not isinstance(scores, Iterable):
        raise TypeError(f"{label} must be an iterable of numbers")
    coerced = []
    for index, value in enumerate(scores):
        number = _number(value, f"{label}[{index}]")
        if not 0.0 <= number <= maximum:
            raise ValueError(
                f"{label}[{index}] must be within 0..{maximum:g}"
            )
        coerced.append(number)
    return tuple(coerced)
