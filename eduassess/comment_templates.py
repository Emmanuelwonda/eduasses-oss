"""Deterministic, school-editable template report comments (no AI).

This is the honest offline alternative to :mod:`eduassess.ai`: a comment
is produced by filling one of four school-editable templates with values
taken only from the student's :class:`~eduassess.gradebook.StudentResult`.
No provider is called, no network is touched, and the output is always
prefixed with a label saying it is template-generated and not AI, so it
can never be mistaken for (or passed off as) an AI or teacher comment.
A teacher should still review it before it is printed, exactly as with
any other draft comment.

Band thresholds -- example only
-------------------------------
The band is chosen from the result average: ``>= 75`` excellent,
``>= 60`` good, ``>= 45`` developing, otherwise needs_support. These
are example thresholds chosen for this package; they are **not** a
national examination body's scale, and a school whose grading policy
differs should treat the band names as labels for its own templates,
not as an official judgement.

Placeholders
------------
Templates may use only these placeholders, each replaced by a value
from the result:

``{average}`` ``{best_subject}`` ``{best_total}``
``{weakest_subject}`` ``{weakest_total}`` ``{subject_count}``
``{strengths}`` ``{weaknesses}``

Anything else is rejected with ``ValueError`` when the
:class:`CommentTemplates` is constructed (and re-checked at generation
time): unknown names, attribute or index access (``{average.real}``,
``{strengths[0]}``), conversions (``{average!r}``), format specs
(``{average:.2f}``), positional fields (``{}``, ``{0}``) and stray or
doubled braces. There is deliberately no placeholder for the student's
name, ID, class or position, and none of those values is ever added to
the output. (Subject names are data from the result and are reproduced
as-is; if a school put a student's name inside a subject name, that is
the school's data, not something this module adds.)

Strengths and weaknesses
------------------------
``strengths`` is every subject scoring ``>= 70``, strongest first
(ties broken by subject name). If no subject reaches 70, ``strengths``
falls back to the single best subject, so the comment can still name a
relative strength rather than claiming a strength that is not there --
read it as "strongest so far", not "excellent". ``weaknesses`` (the
``{weaknesses}`` placeholder and the basis of ``next_steps``) is every
subject scoring ``< 50``, weakest first (ties by subject name); if no
subject is below 50 it falls back to the single weakest subject.
``next_steps`` is one ``"Regular practice in <subject>"`` string per
weakness subject. Best/weakest ties are broken by subject name, so
identical input always produces identical output.
"""
from __future__ import annotations

import math
import string
from dataclasses import dataclass

from .gradebook import StudentResult

TEMPLATE_PROVIDER = "template"
TEMPLATE_VERSION = "eduassess-template-comment/v1"

# Same order of magnitude as the AI comment cap (600 chars in
# eduassess.ai.parse_and_validate): a template is one short comment,
# not an essay. The cap applies to the template text as written.
MAX_TEMPLATE_LENGTH = 600

COMMENT_BANDS = ("excellent", "good", "developing", "needs_support")

# Example thresholds only -- see the module docstring.
_BAND_MINIMUMS = (("excellent", 75.0), ("good", 60.0), ("developing", 45.0))

_STRENGTH_MINIMUM = 70.0
_WEAKNESS_MAXIMUM = 50.0  # strictly below this counts as a weakness

ALLOWED_PLACEHOLDERS = frozenset({
    "average", "best_subject", "best_total", "weakest_subject",
    "weakest_total", "subject_count", "strengths", "weaknesses",
})

# Prefix on every generated comment: template output must never be
# mistaken for AI output or a teacher's own words.
_LABEL = "Template-generated comment (not AI): "

_FORMATTER = string.Formatter()

_DEFAULT_EXCELLENT = (
    "Excellent work this term, with an average of {average}. "
    "Strongest work was in {best_subject} ({best_total}). "
    "Keep stretching in {weakest_subject} ({weakest_total})."
)
_DEFAULT_GOOD = (
    "Good progress this term, with an average of {average}. "
    "Strengths include {strengths}. "
    "Keep building consistency in {weaknesses}."
)
_DEFAULT_DEVELOPING = (
    "Developing steadily, with an average of {average}. "
    "Strengths include {strengths}. "
    "Focus next on regular practice in {weaknesses}."
)
_DEFAULT_NEEDS_SUPPORT = (
    "Needs extra support this term, with an average of {average}. "
    "Strongest work so far was in {best_subject} ({best_total}). "
    "Focus next on regular practice in {weaknesses}."
)


def _validate_template(value: object, label: str) -> str:
    """Return the stripped template or raise ``ValueError``.

    Rejects non-strings, empty/whitespace-only text, text over
    :data:`MAX_TEMPLATE_LENGTH`, and every placeholder form other than
    the exact allowed ``{name}`` placeholders.
    """
    if not isinstance(value, str):
        raise ValueError(f"{label} template must be a string")
    template = value.strip()
    if not template:
        raise ValueError(f"{label} template must not be empty")
    if len(template) > MAX_TEMPLATE_LENGTH:
        raise ValueError(
            f"{label} template must be at most {MAX_TEMPLATE_LENGTH} "
            "characters"
        )
    try:
        parsed = list(_FORMATTER.parse(template))
    except ValueError as exc:
        # Single '{' or '}' with no matching partner.
        raise ValueError(
            f"{label} template contains a stray brace: {exc}"
        ) from exc
    for literal, field_name, format_spec, conversion in parsed:
        if "{" in literal or "}" in literal:
            # Doubled braces ({{ / }}) are literal braces in
            # str.format; templates here may not contain braces at
            # all outside a placeholder.
            raise ValueError(
                f"{label} template must not contain literal braces; "
                "only the allowed {placeholder} forms may use braces"
            )
        if field_name is None:
            continue
        if conversion is not None:
            raise ValueError(
                f"{label} template placeholder {{{field_name}}} must not "
                "use a conversion (!r/!s/!a)"
            )
        if format_spec:
            raise ValueError(
                f"{label} template placeholder {{{field_name}}} must not "
                "use a format spec"
            )
        if field_name not in ALLOWED_PLACEHOLDERS:
            raise ValueError(
                f"{label} template uses unknown placeholder "
                f"{{{field_name}}}; allowed placeholders are "
                + ", ".join("{%s}" % name
                            for name in sorted(ALLOWED_PLACEHOLDERS))
            )
    return template


@dataclass(frozen=True)
class CommentTemplates:
    """The four school-editable comment templates, one per band.

    Every field defaults to the package's example wording, so a school
    can override just the bands it wants to reword, e.g.
    ``CommentTemplates(excellent="...")``. All four are validated at
    construction (see the module docstring for the placeholder rules),
    so an unsafe template fails where it is defined, not halfway
    through printing a class set of report cards.
    """

    excellent: str = _DEFAULT_EXCELLENT
    good: str = _DEFAULT_GOOD
    developing: str = _DEFAULT_DEVELOPING
    needs_support: str = _DEFAULT_NEEDS_SUPPORT

    def __post_init__(self) -> None:
        for band in COMMENT_BANDS:
            object.__setattr__(
                self, band, _validate_template(getattr(self, band), band)
            )

    def for_band(self, band: str) -> str:
        """The template text for ``band`` (one of :data:`COMMENT_BANDS`)."""
        if band not in COMMENT_BANDS:
            raise ValueError(
                f"band must be one of {COMMENT_BANDS}, got {band!r}"
            )
        return getattr(self, band)


DEFAULT_COMMENT_TEMPLATES = CommentTemplates()


def _clean_str_tuple(value: object, label: str) -> tuple[str, ...]:
    if isinstance(value, str) or not isinstance(value, (tuple, list)):
        raise ValueError(f"{label} must be a tuple of strings")
    items = tuple(value)
    if not all(isinstance(item, str) and item.strip() for item in items):
        raise ValueError(f"{label} must be a tuple of non-empty strings")
    return items


@dataclass(frozen=True)
class TemplateComment:
    """One generated template comment.

    ``strengths`` holds subject names (strongest first) and
    ``next_steps`` one practice suggestion per weakness subject; see
    the module docstring for exactly how both are derived. ``provider``
    and ``template_version`` identify the source the way
    ``CommentSuggestion`` identifies an AI draft, so a host can record
    in its audit trail that this text came from a template, not AI.
    """

    comment: str
    strengths: tuple[str, ...]
    next_steps: tuple[str, ...]
    band: str
    provider: str = TEMPLATE_PROVIDER
    template_version: str = TEMPLATE_VERSION

    def __post_init__(self) -> None:
        if not isinstance(self.comment, str) or not self.comment.strip():
            raise ValueError("comment must be a non-empty string")
        object.__setattr__(self, "comment", self.comment.strip())
        object.__setattr__(
            self, "strengths", _clean_str_tuple(self.strengths, "strengths")
        )
        object.__setattr__(
            self, "next_steps",
            _clean_str_tuple(self.next_steps, "next_steps"),
        )
        if self.band not in COMMENT_BANDS:
            raise ValueError(
                f"band must be one of {COMMENT_BANDS}, got {self.band!r}"
            )


def _band_for_average(average: float) -> str:
    for band, minimum in _BAND_MINIMUMS:
        if average >= minimum:
            return band
    return "needs_support"


def _fmt_number(value: float) -> str:
    """``82.0`` -> ``"82"``, ``82.50`` -> ``"82.5"`` (as in the PDF)."""
    number = float(value)
    if number == int(number):
        return str(int(number))
    return f"{number:.2f}".rstrip("0").rstrip(".")


def _name_key(subject) -> tuple[str, str]:
    # Deterministic tie-break by subject name: case-insensitive first,
    # then the exact spelling, so ordering never depends on input order.
    return (subject.subject.casefold(), subject.subject)


def generate_template_comment(
    result: StudentResult,
    templates: CommentTemplates | None = None,
) -> TemplateComment:
    """Generate a deterministic template comment for ``result``.

    ``templates=None`` uses :data:`DEFAULT_COMMENT_TEMPLATES`. Raises
    ``ValueError`` if the result has no subjects (there is nothing
    honest to comment on) or carries a non-finite average/total, and
    ``TypeError`` if ``templates`` is not a :class:`CommentTemplates`.
    The student's name, ID, class and position are never read.
    """
    if templates is None:
        templates = DEFAULT_COMMENT_TEMPLATES
    if not isinstance(templates, CommentTemplates):
        raise TypeError(
            "templates must be a CommentTemplates or None, got "
            f"{type(templates).__name__}"
        )
    subjects = tuple(result.subjects)
    if not subjects:
        raise ValueError(
            "cannot generate a template comment for a result with no "
            "subjects recorded"
        )
    if not math.isfinite(result.average) or not all(
        math.isfinite(s.total) for s in subjects
    ):
        raise ValueError("result average and subject totals must be finite")

    band = _band_for_average(result.average)
    # Re-validate at generation time as well as construction: the
    # dataclass is frozen, but a host could have bypassed __init__.
    template = _validate_template(templates.for_band(band), band)

    strongest_first = sorted(
        subjects, key=lambda s: (-s.total, *_name_key(s))
    )
    weakest_first = sorted(
        subjects, key=lambda s: (s.total, *_name_key(s))
    )
    best, weakest = strongest_first[0], weakest_first[0]

    strength_subjects = [
        s for s in strongest_first if s.total >= _STRENGTH_MINIMUM
    ] or [best]
    weakness_subjects = [
        s for s in weakest_first if s.total < _WEAKNESS_MAXIMUM
    ] or [weakest]

    values = {
        "average": _fmt_number(result.average),
        "best_subject": best.subject,
        "best_total": _fmt_number(best.total),
        "weakest_subject": weakest.subject,
        "weakest_total": _fmt_number(weakest.total),
        "subject_count": str(len(subjects)),
        "strengths": ", ".join(s.subject for s in strength_subjects),
        "weaknesses": ", ".join(s.subject for s in weakness_subjects),
    }
    # Manual substitution from the validated parse: values (subject
    # names included) are inserted as data and never re-parsed, so a
    # subject name containing braces cannot become a placeholder.
    rendered = "".join(
        literal + (values[field_name] if field_name is not None else "")
        for literal, field_name, _spec, _conv in _FORMATTER.parse(template)
    )
    return TemplateComment(
        comment=_LABEL + rendered,
        strengths=tuple(s.subject for s in strength_subjects),
        next_steps=tuple(
            f"Regular practice in {s.subject}" for s in weakness_subjects
        ),
        band=band,
    )
