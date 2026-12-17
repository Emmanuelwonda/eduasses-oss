"""Report-card completeness: attendance, domains, remarks, promotion.

Nigerian/West African report cards typically carry more than subject
scores: attendance, affective and psychomotor domain ratings,
class-teacher and principal remarks, and a promotion decision. This
module models those pieces in the framework-free core.

Honesty rules, enforced in code:

* Attendance is only ever what the school recorded -- present/absent
  counts are validated, never derived or invented.
* Domain trait lists are configured by each school. The example traits
  below are labelled examples; this package makes no claim that they
  match any national curriculum or examination body's list.
* Ratings are whole numbers on a 1-5 scale.
* Remarks always carry an author; unattributed remarks are rejected.
* The promotion engine decides only from the student's real subject
  totals and the school's configured rules, and says ``review`` --
  with reasons -- when data needed for a decision is missing.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .gradebook import StudentResult

DOMAIN_AFFECTIVE = "affective"
DOMAIN_PSYCHOMOTOR = "psychomotor"
DOMAINS = (DOMAIN_AFFECTIVE, DOMAIN_PSYCHOMOTOR)

ROLE_CLASS_TEACHER = "class_teacher"
ROLE_PRINCIPAL = "principal"
REMARK_ROLES = (ROLE_CLASS_TEACHER, ROLE_PRINCIPAL)

# Example only -- schools must configure their own trait lists. These
# are common report-card headings, not a national standard.
EXAMPLE_AFFECTIVE_TRAITS: tuple[str, ...] = (
    "Punctuality",
    "Neatness",
    "Politeness",
    "Honesty",
    "Cooperation",
    "Attentiveness",
)
EXAMPLE_PSYCHOMOTOR_TRAITS: tuple[str, ...] = (
    "Handwriting",
    "Drawing and painting",
    "Sports and games",
    "Crafts",
    "Musical skills",
    "Handling of tools",
)


def _require_int(value, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{label} must be a whole number")
    return value


@dataclass(frozen=True)
class AttendanceSummary:
    """Recorded attendance for one term.

    ``total_days`` is the number of days school was open; when omitted
    it is present + absent. It may exceed present + absent (for
    example when some days are unmarked), but never be less.
    """

    days_present: int
    days_absent: int
    total_days: int | None = None

    def __post_init__(self) -> None:
        _require_int(self.days_present, "days_present")
        _require_int(self.days_absent, "days_absent")
        if self.days_present < 0 or self.days_absent < 0:
            raise ValueError("attendance days must not be negative")
        total = self.total_days
        if total is None:
            total = self.days_present + self.days_absent
            object.__setattr__(self, "total_days", total)
        _require_int(total, "total_days")
        if total <= 0:
            raise ValueError("total_days must be positive")
        if self.days_present + self.days_absent > total:
            raise ValueError(
                "days_present + days_absent must not exceed total_days"
            )

    @property
    def percentage(self) -> float:
        """Attendance percentage: present / total_days * 100."""
        return round(self.days_present / self.total_days * 100.0, 2)

    def to_dict(self) -> dict:
        return {
            "days_present": self.days_present,
            "days_absent": self.days_absent,
            "total_days": self.total_days,
            "percentage": self.percentage,
        }


@dataclass(frozen=True)
class DomainConfig:
    """School-configured affective/psychomotor trait lists."""

    affective_traits: tuple[str, ...] = EXAMPLE_AFFECTIVE_TRAITS
    psychomotor_traits: tuple[str, ...] = EXAMPLE_PSYCHOMOTOR_TRAITS

    def __post_init__(self) -> None:
        for label, traits in (
            ("affective_traits", self.affective_traits),
            ("psychomotor_traits", self.psychomotor_traits),
        ):
            cleaned = tuple(str(t).strip() for t in traits)
            if any(not t for t in cleaned):
                raise ValueError(f"{label} must not contain empty traits")
            if len(set(cleaned)) != len(cleaned):
                raise ValueError(f"{label} contains duplicate traits")
            object.__setattr__(self, label, cleaned)

    def traits_for(self, domain: str) -> tuple[str, ...]:
        if domain == DOMAIN_AFFECTIVE:
            return self.affective_traits
        if domain == DOMAIN_PSYCHOMOTOR:
            return self.psychomotor_traits
        raise ValueError(f"unknown domain: {domain!r}")


@dataclass(frozen=True)
class DomainRating:
    """One trait rating on the 1-5 scale (5 is highest)."""

    domain: str
    trait: str
    rating: int
    rated_by: str = ""

    def __post_init__(self) -> None:
        if self.domain not in DOMAINS:
            raise ValueError(f"domain must be one of {DOMAINS}")
        if not self.trait.strip():
            raise ValueError("trait must not be empty")
        _require_int(self.rating, "rating")
        if not 1 <= self.rating <= 5:
            raise ValueError("rating must be a whole number from 1 to 5")
        object.__setattr__(self, "trait", self.trait.strip())
        object.__setattr__(self, "rated_by", self.rated_by.strip())

    def to_dict(self) -> dict:
        return {
            "domain": self.domain,
            "trait": self.trait,
            "rating": self.rating,
            "rated_by": self.rated_by,
        }


def validate_domain_ratings(ratings, config: DomainConfig | None = None) -> tuple[DomainRating, ...]:
    """Validate ratings against the school's configured trait lists.

    Unknown traits and duplicate (domain, trait) pairs raise
    ``ValueError`` -- a rating for a trait the school does not use
    must not silently appear on a report card.
    """
    config = config or DomainConfig()
    ratings = tuple(ratings)
    seen: set[tuple[str, str]] = set()
    for rating in ratings:
        if not isinstance(rating, DomainRating):
            raise ValueError("ratings must be DomainRating objects")
        if rating.trait not in config.traits_for(rating.domain):
            raise ValueError(
                f"{rating.trait!r} is not a configured {rating.domain} trait"
            )
        key = (rating.domain, rating.trait)
        if key in seen:
            raise ValueError(f"duplicate rating for {rating.domain} trait {rating.trait!r}")
        seen.add(key)
    return ratings


@dataclass(frozen=True)
class Remark:
    """A class-teacher or principal remark, always attributed."""

    role: str
    text: str
    author: str

    def __post_init__(self) -> None:
        if self.role not in REMARK_ROLES:
            raise ValueError(f"remark role must be one of {REMARK_ROLES}")
        if not self.text.strip():
            raise ValueError("remark text must not be empty")
        if not self.author.strip():
            raise ValueError("remark author must be identified")
        object.__setattr__(self, "text", self.text.strip())
        object.__setattr__(self, "author", self.author.strip())

    @property
    def label(self) -> str:
        return "Class teacher's remark" if self.role == ROLE_CLASS_TEACHER else "Principal's remark"

    def to_dict(self) -> dict:
        return {"role": self.role, "text": self.text, "author": self.author}


@dataclass(frozen=True)
class PromotionRules:
    """School-configured promotion rules. Defaults are examples only."""

    min_average: float = 40.0
    max_failed_subjects: int = 2
    pass_mark: float = 40.0
    core_subjects: tuple[str, ...] = ()
    core_pass_mark: float = 40.0

    def __post_init__(self) -> None:
        for label, value in (
            ("min_average", self.min_average),
            ("pass_mark", self.pass_mark),
            ("core_pass_mark", self.core_pass_mark),
        ):
            if not 0 <= value <= 100:
                raise ValueError(f"{label} must be within 0..100")
        _require_int(self.max_failed_subjects, "max_failed_subjects")
        if self.max_failed_subjects < 0:
            raise ValueError("max_failed_subjects must not be negative")
        core = tuple(str(s).strip() for s in self.core_subjects)
        if any(not s for s in core):
            raise ValueError("core_subjects must not contain empty names")
        if len(set(core)) != len(core):
            raise ValueError("core_subjects contains duplicates")
        object.__setattr__(self, "core_subjects", core)


@dataclass(frozen=True)
class PromotionDecision:
    """Engine output: decision plus human-readable reasons.

    ``decision`` is ``"promoted"``, ``"not_promoted"`` or ``"review"``
    (data needed for a decision is missing; a human must decide).
    """

    decision: str
    reasons: tuple[str, ...]
    average: float | None = None
    failed_subjects: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.decision not in ("promoted", "not_promoted", "review"):
            raise ValueError(f"unknown promotion decision: {self.decision!r}")

    @property
    def label(self) -> str:
        return {
            "promoted": "Promoted",
            "not_promoted": "Not promoted",
            "review": "Promotion: review required",
        }[self.decision]

    def to_dict(self) -> dict:
        return {
            "decision": self.decision,
            "reasons": list(self.reasons),
            "average": self.average,
            "failed_subjects": list(self.failed_subjects),
        }


def evaluate_promotion(result: StudentResult,
                       rules: PromotionRules | None = None) -> PromotionDecision:
    """Decide promotion from real subject totals + configured rules.

    Every rule contributes a reason citing the actual numbers, pass or
    fail, so the decision can be explained to a parent. Missing data
    (no subjects recorded, or a configured core subject absent) yields
    ``review`` instead of guessing.
    """
    rules = rules or PromotionRules()
    if not result.subjects:
        return PromotionDecision(
            "review",
            ("No subjects recorded; promotion cannot be decided from scores.",),
            average=None,
            failed_subjects=(),
        )

    totals = {s.subject: s.total for s in result.subjects}
    failed = tuple(
        s.subject for s in result.subjects if s.total < rules.pass_mark
    )
    reasons: list[str] = []
    missing_core = [s for s in rules.core_subjects if s not in totals]

    average_ok = result.average >= rules.min_average
    reasons.append(
        f"Average {result.average} {'meets' if average_ok else 'is below'} "
        f"the minimum average of {rules.min_average}."
    )
    failed_ok = len(failed) <= rules.max_failed_subjects
    reasons.append(
        f"Failed {len(failed)} subject(s) below the pass mark of "
        f"{rules.pass_mark}"
        + (f" ({', '.join(failed)})" if failed else "")
        + f"; at most {rules.max_failed_subjects} allowed."
    )
    core_ok = True
    for subject in rules.core_subjects:
        if subject in missing_core:
            reasons.append(f"Core subject {subject} has no recorded score.")
            core_ok = False
        else:
            ok = totals[subject] >= rules.core_pass_mark
            core_ok = core_ok and ok
            reasons.append(
                f"Core subject {subject}: {totals[subject]} "
                f"{'meets' if ok else 'is below'} the core pass mark "
                f"of {rules.core_pass_mark}."
            )

    if missing_core:
        decision = "review"
        reasons.append(
            "Decision needs review: core subject score(s) are missing."
        )
    elif average_ok and failed_ok and core_ok:
        decision = "promoted"
    else:
        decision = "not_promoted"
    return PromotionDecision(
        decision, tuple(reasons), average=result.average,
        failed_subjects=failed,
    )


@dataclass(frozen=True)
class ReportCardExtras:
    """Optional report-card sections beyond subject scores.

    Every field is optional; renderers omit a section cleanly when it
    is absent instead of printing blanks or invented values.
    """

    attendance: AttendanceSummary | None = None
    domain_ratings: tuple[DomainRating, ...] = ()
    remarks: tuple[Remark, ...] = ()
    promotion: PromotionDecision | None = None
    domain_config: DomainConfig = field(default_factory=DomainConfig)

    def __post_init__(self) -> None:
        if self.attendance is not None and not isinstance(
            self.attendance, AttendanceSummary
        ):
            raise ValueError("attendance must be an AttendanceSummary")
        object.__setattr__(
            self, "domain_ratings",
            validate_domain_ratings(self.domain_ratings, self.domain_config),
        )
        remarks = tuple(self.remarks)
        roles = [r.role for r in remarks]
        if len(set(roles)) != len(roles):
            raise ValueError("only one remark per role is allowed")
        for remark in remarks:
            if not isinstance(remark, Remark):
                raise ValueError("remarks must be Remark objects")
        object.__setattr__(self, "remarks", remarks)
        if self.promotion is not None and not isinstance(
            self.promotion, PromotionDecision
        ):
            raise ValueError("promotion must be a PromotionDecision")

    @property
    def is_empty(self) -> bool:
        return (
            self.attendance is None
            and not self.domain_ratings
            and not self.remarks
            and self.promotion is None
        )

    def ratings_for(self, domain: str) -> tuple[DomainRating, ...]:
        """Ratings for one domain, in the school's configured order."""
        order = {trait: i for i, trait in enumerate(
            self.domain_config.traits_for(domain)
        )}
        return tuple(sorted(
            (r for r in self.domain_ratings if r.domain == domain),
            key=lambda r: order[r.trait],
        ))

    def to_dict(self) -> dict:
        return {
            "attendance": self.attendance.to_dict() if self.attendance else None,
            "domain_ratings": [r.to_dict() for r in self.domain_ratings],
            "remarks": [r.to_dict() for r in self.remarks],
            "promotion": self.promotion.to_dict() if self.promotion else None,
        }
