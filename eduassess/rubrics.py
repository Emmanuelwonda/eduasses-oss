"""Rubric engine (v1.8): criteria x levels, weighted totals.

Framework-free. A rubric is criteria, each with a weight and ordered
levels (label, points, descriptor). Grading selects one level per
criterion; the weighted total normalises each criterion by its own
maximum level points, so criteria with different point scales still
combine by weight alone::

    percent = 100 * sum(weight * points / max_points) / sum(weight)

Validation is explicit and total: duplicate criterion/level names,
non-positive weights, negative points, empty descriptors lists and
unknown selections are all reported, never silently repaired.
"""
from __future__ import annotations

import html
import math
from dataclasses import dataclass, field


@dataclass(frozen=True)
class RubricLevel:
    label: str
    points: float
    descriptor: str = ""


@dataclass(frozen=True)
class RubricCriterion:
    name: str
    weight: float = 1.0
    levels: tuple = ()  # tuple[RubricLevel, ...]

    @property
    def max_points(self) -> float:
        return max((level.points for level in self.levels), default=0.0)


@dataclass(frozen=True)
class Rubric:
    title: str
    criteria: tuple = ()  # tuple[RubricCriterion, ...]


@dataclass(frozen=True)
class CriterionGrade:
    criterion: str
    level_label: str
    points: float
    max_points: float
    weight: float
    weighted_fraction: float  # weight * points / max_points


@dataclass(frozen=True)
class RubricGrade:
    per_criterion: tuple = ()
    weighted_total: float = 0.0   # sum of weighted fractions
    weighted_max: float = 0.0     # sum of weights
    percent: float = 0.0

    def scaled_to(self, max_marks: float) -> float:
        """This grade expressed out of ``max_marks`` (2dp)."""
        if max_marks <= 0:
            raise ValueError("max_marks must be positive")
        return round(self.percent / 100.0 * max_marks, 2)


def _finite(value) -> bool:
    return isinstance(value, (int, float)) and math.isfinite(value)


def validate_rubric(rubric: Rubric) -> list:
    """All structural problems with ``rubric`` (empty list = valid)."""
    errors = []
    if not (rubric.title or "").strip():
        errors.append("rubric title must not be empty")
    if not rubric.criteria:
        errors.append("rubric must have at least one criterion")
    seen_criteria = set()
    for criterion in rubric.criteria:
        name = (criterion.name or "").strip()
        if not name:
            errors.append("criterion name must not be empty")
        elif name.lower() in seen_criteria:
            errors.append(f"duplicate criterion: {name}")
        seen_criteria.add(name.lower())
        if not _finite(criterion.weight) or criterion.weight <= 0:
            errors.append(f"criterion {name or '?'}: weight must be positive")
        if len(criterion.levels) < 2:
            errors.append(
                f"criterion {name or '?'}: at least two levels are required"
            )
        seen_levels = set()
        for level in criterion.levels:
            label = (level.label or "").strip()
            if not label:
                errors.append(f"criterion {name or '?'}: level label empty")
            elif label.lower() in seen_levels:
                errors.append(
                    f"criterion {name or '?'}: duplicate level {label}"
                )
            seen_levels.add(label.lower())
            if not _finite(level.points) or level.points < 0:
                errors.append(
                    f"criterion {name or '?'} level {label or '?'}: "
                    "points must be zero or more"
                )
        if criterion.levels and criterion.max_points <= 0:
            errors.append(
                f"criterion {name or '?'}: highest level must score "
                "more than zero points"
            )
    return errors


def rubric_from_dicts(title: str, criteria) -> Rubric:
    """Build a Rubric from JSON-ready dicts (the storage shape).

    ``criteria`` is a list of ``{"name", "weight", "levels":
    [{"label", "points", "descriptor"}]}``. Raises ``ValueError``
    listing every problem; nothing is repaired silently.
    """
    built = []
    if not isinstance(criteria, (list, tuple)):
        raise ValueError("rubric criteria must be a list")
    for entry in criteria:
        if not isinstance(entry, dict):
            raise ValueError("each rubric criterion must be an object")
        levels = []
        for level in entry.get("levels") or ():
            if not isinstance(level, dict):
                raise ValueError("each rubric level must be an object")
            try:
                points = float(level.get("points"))
            except (TypeError, ValueError):
                raise ValueError(
                    "rubric level points must be a number"
                ) from None
            levels.append(RubricLevel(
                label=str(level.get("label") or "").strip(),
                points=points,
                descriptor=str(level.get("descriptor") or "").strip(),
            ))
        try:
            weight = float(entry.get("weight", 1.0))
        except (TypeError, ValueError):
            raise ValueError("rubric criterion weight must be a number") from None
        built.append(RubricCriterion(
            name=str(entry.get("name") or "").strip(),
            weight=weight,
            levels=tuple(levels),
        ))
    rubric = Rubric(title=str(title or "").strip(), criteria=tuple(built))
    errors = validate_rubric(rubric)
    if errors:
        raise ValueError("; ".join(errors))
    return rubric


def rubric_to_dicts(rubric: Rubric) -> list:
    """JSON-ready storage shape for ``rubric`` (see rubric_from_dicts)."""
    return [
        {
            "name": criterion.name,
            "weight": criterion.weight,
            "levels": [
                {
                    "label": level.label,
                    "points": level.points,
                    "descriptor": level.descriptor,
                }
                for level in criterion.levels
            ],
        }
        for criterion in rubric.criteria
    ]


def parse_rubric_spec(title: str, text: str) -> Rubric:
    """Parse the staff builder's line format into a Rubric.

    One criterion per line::

        Content | 2 | Excellent:4:Full, accurate answer; Good:3:Mostly complete; Weak:1:Gaps

    i.e. ``name | weight | label:points:descriptor; ...`` (weight
    and descriptors optional). Blank lines and ``#`` comments are
    ignored. Raises ``ValueError`` with line numbers on problems.
    """
    criteria = []
    for number, raw in enumerate((text or "").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [part.strip() for part in line.split("|")]
        if len(parts) not in (2, 3):
            raise ValueError(
                f"line {number}: use 'Criterion | weight | "
                "Level:points:descriptor; ...'"
            )
        name = parts[0]
        if len(parts) == 3:
            try:
                weight = float(parts[1] or 1)
            except ValueError:
                raise ValueError(
                    f"line {number}: weight must be a number"
                ) from None
            levels_text = parts[2]
        else:
            weight = 1.0
            levels_text = parts[1]
        levels = []
        for chunk in levels_text.split(";"):
            chunk = chunk.strip()
            if not chunk:
                continue
            fields = [field.strip() for field in chunk.split(":", 2)]
            if len(fields) < 2:
                raise ValueError(
                    f"line {number}: each level is "
                    "'Label:points' or 'Label:points:descriptor'"
                )
            try:
                points = float(fields[1])
            except ValueError:
                raise ValueError(
                    f"line {number}: level points must be a number"
                ) from None
            levels.append({
                "label": fields[0],
                "points": points,
                "descriptor": fields[2] if len(fields) > 2 else "",
            })
        criteria.append(
            {"name": name, "weight": weight, "levels": levels}
        )
    if not criteria:
        raise ValueError("enter at least one criterion line")
    return rubric_from_dicts(title, criteria)


def grade_rubric(rubric: Rubric, selections) -> RubricGrade:
    """Grade ``selections`` ({criterion name: level label}).

    Every criterion must be selected exactly once and every label
    must exist; otherwise ``ValueError`` lists what is missing or
    unknown. Matching is case-insensitive on names/labels.
    """
    errors = validate_rubric(rubric)
    if errors:
        raise ValueError("; ".join(errors))
    selections = selections or {}
    by_name = {
        str(key).strip().lower(): str(value).strip()
        for key, value in selections.items()
    }
    known = {criterion.name.lower() for criterion in rubric.criteria}
    unknown = sorted(set(by_name) - known)
    if unknown:
        raise ValueError(
            "unknown criterion in selections: " + ", ".join(unknown)
        )
    per_criterion = []
    for criterion in rubric.criteria:
        label = by_name.get(criterion.name.lower())
        if label is None or label == "":
            raise ValueError(
                f"no level selected for criterion: {criterion.name}"
            )
        level = next(
            (item for item in criterion.levels
             if item.label.lower() == label.lower()),
            None,
        )
        if level is None:
            raise ValueError(
                f"criterion {criterion.name}: unknown level {label!r}"
            )
        fraction = (
            criterion.weight * level.points / criterion.max_points
        )
        per_criterion.append(CriterionGrade(
            criterion=criterion.name,
            level_label=level.label,
            points=level.points,
            max_points=criterion.max_points,
            weight=criterion.weight,
            weighted_fraction=round(fraction, 6),
        ))
    weighted_total = round(
        sum(item.weighted_fraction for item in per_criterion), 6
    )
    weighted_max = round(
        sum(criterion.weight for criterion in rubric.criteria), 6
    )
    percent = (
        round(weighted_total / weighted_max * 100.0, 2)
        if weighted_max else 0.0
    )
    return RubricGrade(
        per_criterion=tuple(per_criterion),
        weighted_total=weighted_total,
        weighted_max=weighted_max,
        percent=percent,
    )


def render_rubric_html(rubric: Rubric, school_name: str = "") -> str:
    """Printable standalone rubric sheet (criteria x levels table)."""
    errors = validate_rubric(rubric)
    if errors:
        raise ValueError("; ".join(errors))
    level_count = max(len(c.levels) for c in rubric.criteria)
    rows = []
    for criterion in rubric.criteria:
        cells = [
            f"<th>{html.escape(criterion.name)}"
            f"<br><small>weight {criterion.weight:g}</small></th>"
        ]
        for level in criterion.levels:
            descriptor = (
                f"<br>{html.escape(level.descriptor)}"
                if level.descriptor else ""
            )
            cells.append(
                f"<td><strong>{html.escape(level.label)}</strong> "
                f"({level.points:g} pts){descriptor}</td>"
            )
        cells.extend("<td></td>" for _ in range(
            level_count - len(criterion.levels)
        ))
        rows.append("<tr>" + "".join(cells) + "</tr>")
    school = (
        f"<p>{html.escape(school_name)}</p>" if school_name else ""
    )
    return (
        "<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        f"<title>{html.escape(rubric.title)}</title>"
        "<style>body{font-family:sans-serif;margin:2rem}"
        "table{border-collapse:collapse}td,th{border:1px solid #999;"
        "padding:.5rem;vertical-align:top;text-align:left}</style>"
        f"</head><body>{school}<h1>{html.escape(rubric.title)}</h1>"
        "<table><tbody>" + "".join(rows) + "</tbody></table>"
        "<p>Weighted total: each criterion counts by its weight, "
        "normalised by its highest level.</p></body></html>"
    )
