"""CA (continuous assessment) components: derivation of the CA total.

Added in 1.5.0. Pure, zero-dependency.

A school may split CA into named components (for example a quiz, an
assignment and a class test), each with its own maximum mark and a
weight *within CA*. The derived CA total is the weighted sum of the
component percentages, scaled to the CA maximum::

    derived = ca_max * sum(weight_i * score_i / max_i) / sum(weight_i)

Weights therefore need not sum to 100 (or to anything in particular);
only their ratios matter. They must each be positive.

Missing-component policy (explicit, and tested): a component with no
recorded score for a student is **excluded and the remaining weights
are renormalised** -- it is *not* treated as zero. A recorded zero is
a real score and counts in full. When no component score is recorded
at all, :func:`derive_ca_total` returns ``None`` and the caller falls
back to the manually entered CA mark, exactly as before 1.5.0.
Precedence in the Django layer: any recorded component score for a
student/subject/term/session means the derived CA wins over the
manual CA mark, and results label that subject's CA as derived.

Rounding: the derived total is rounded to two decimal places with
Python's round-half-to-even, matching the rest of the gradebook
(``weighted_total`` rounds the same way). The unrounded value is kept
on the result for inspection.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class AssessmentComponent:
    """One CA component definition, e.g. ``("Quiz 1", 10, 20)``.

    ``max_score`` is the component's own maximum mark; ``weight`` is
    its weight within CA (relative -- ratios are what matter).
    """

    name: str
    max_score: float
    weight: float

    def __post_init__(self) -> None:
        name = str(self.name or "").strip()
        if not name:
            raise ValueError("component name must not be empty")
        object.__setattr__(self, "name", name)
        for field in ("max_score", "weight"):
            value = getattr(self, field)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"component {field} must be a number")
            if not math.isfinite(value):
                raise ValueError(f"component {field} must be finite")
            object.__setattr__(self, field, float(value))
        if self.max_score <= 0:
            raise ValueError(
                f"component {name!r} max_score must be positive"
            )
        if self.weight <= 0:
            raise ValueError(f"component {name!r} weight must be positive")

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "max_score": self.max_score,
            "weight": self.weight,
        }


def validate_components(
    components: Iterable[AssessmentComponent],
) -> tuple[AssessmentComponent, ...]:
    """Validate a component configuration; return it as a tuple.

    Names must be unique (compared case-insensitively, since CSV
    column headers and staff typing vary in case). An empty
    configuration is valid and means "no components configured" --
    manual CA entry applies, as before 1.5.0.
    """
    cleaned = tuple(components)
    seen: dict[str, str] = {}
    for component in cleaned:
        if not isinstance(component, AssessmentComponent):
            raise ValueError(
                "components must be AssessmentComponent values, got "
                f"{type(component).__name__}"
            )
        key = component.name.casefold()
        if key in seen:
            raise ValueError(
                f"duplicate component name {component.name!r} "
                f"(already have {seen[key]!r})"
            )
        seen[key] = component.name
    return cleaned


def components_from_dicts(rows) -> tuple[AssessmentComponent, ...]:
    """Build components from ``[{name, max_score|max, weight}, ...]``."""
    components = []
    for row in rows or []:
        if not isinstance(row, Mapping):
            raise ValueError(
                "each component must be an object like "
                '{"name": "Quiz 1", "max_score": 10, "weight": 20}'
            )
        max_score = row.get("max_score", row.get("max"))
        components.append(
            AssessmentComponent(
                name=row.get("name", ""),
                max_score=max_score,
                weight=row.get("weight"),
            )
        )
    return validate_components(components)


@dataclass(frozen=True)
class DerivedCA:
    """A CA total derived from component scores.

    ``total`` is scaled to ``ca_max`` and rounded to two decimals;
    ``unrounded_total`` is the value before rounding. ``present`` and
    ``missing`` name the components that did/did not have a recorded
    score; ``renormalised`` is True when at least one configured
    component was missing (and therefore excluded, per the module
    policy). ``source`` is always ``"components"`` so callers can
    label derived CA distinctly from manual CA.
    """

    total: float
    unrounded_total: float
    ca_max: float
    present: tuple[str, ...]
    missing: tuple[str, ...]
    renormalised: bool
    source: str = "components"

    def to_dict(self) -> dict:
        return {
            "total": self.total,
            "ca_max": self.ca_max,
            "present": list(self.present),
            "missing": list(self.missing),
            "renormalised": self.renormalised,
            "source": self.source,
        }


def derive_ca_total(
    component_scores: Mapping[str, float | None],
    components: Iterable[AssessmentComponent],
    ca_max: float,
) -> DerivedCA | None:
    """Derive the CA total from recorded component scores.

    ``component_scores`` maps component name -> recorded score; a
    name absent from the mapping, or mapped to ``None``, is missing
    (excluded and renormalised -- see the module docstring). Names
    that are not configured components raise ``ValueError`` rather
    than being silently dropped, and a recorded score outside
    ``0..max_score`` raises too. Returns ``None`` when no component
    score is recorded (manual CA applies).
    """
    configured = validate_components(components)
    if isinstance(ca_max, bool) or not isinstance(ca_max, (int, float)):
        raise ValueError("ca_max must be a number")
    if not math.isfinite(ca_max) or ca_max <= 0:
        raise ValueError("ca_max must be positive")
    by_key = {c.name.casefold(): c for c in configured}
    recorded: dict[str, float] = {}
    for name, score in (component_scores or {}).items():
        component = by_key.get(str(name).strip().casefold())
        if component is None:
            raise ValueError(f"unknown CA component {name!r}")
        if score is None:
            continue
        if isinstance(score, bool) or not isinstance(score, (int, float)):
            raise ValueError(
                f"component {component.name!r} score must be a number"
            )
        if not math.isfinite(score) or not 0 <= score <= component.max_score:
            raise ValueError(
                f"component {component.name!r} score must be between "
                f"0 and {component.max_score:g}"
            )
        if component.name in recorded:
            raise ValueError(
                f"duplicate score for component {component.name!r}"
            )
        recorded[component.name] = float(score)
    if not recorded:
        return None
    present = tuple(c.name for c in configured if c.name in recorded)
    missing = tuple(c.name for c in configured if c.name not in recorded)
    weight_sum = sum(
        c.weight for c in configured if c.name in recorded
    )
    weighted = sum(
        c.weight * recorded[c.name] / c.max_score
        for c in configured
        if c.name in recorded
    )
    unrounded = float(ca_max) * weighted / weight_sum
    return DerivedCA(
        total=round(unrounded, 2),
        unrounded_total=unrounded,
        ca_max=float(ca_max),
        present=present,
        missing=missing,
        renormalised=bool(missing),
    )
