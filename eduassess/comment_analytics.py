"""Comment-quality analytics over plain records (framework-free core).

Added in 1.4.0. Pure functions only: nothing is read from or written
to storage, no student names (or any other identifiers) are accepted
or returned, and every rate carries its denominator so a small or
empty sample is never dressed up as a precise-looking percentage.

What this measures -- and what it does not: how often teachers
approved, edited or rejected drafted report comments, and how much
they changed the text when they kept it. It does **not** measure AI
quality. A high edit rate may mean weak drafts, strict teachers, a
house style the drafts do not match, or a tiny sample; the numbers
here cannot tell those apart. Read them with the denominators and
the ``small_sample`` flag, not as a league table.
"""
from __future__ import annotations

import difflib
import statistics
from collections.abc import Iterable, Mapping

__all__ = ["edit_similarity", "summarise_comment_quality"]

#: Sources with their own bucket. Anything else (including a missing
#: or empty source) is bucketed as ``"other"`` -- see
#: :func:`summarise_comment_quality`.
KNOWN_SOURCES = ("ai", "template")
OTHER_SOURCE = "other"

#: Statuses a record may carry. ``pending`` is undecided; the other
#: three are the decisions that form the rate denominator.
STATUSES = ("pending", "approved", "edited", "rejected")
DECIDED_STATUSES = ("approved", "edited", "rejected")

#: A bucket with fewer decided records than this is flagged
#: ``small_sample``: its rates swing wildly on one decision.
SMALL_SAMPLE_THRESHOLD = 10


def _normalise(text) -> str:
    """``None`` -> ``""``; strip and collapse whitespace runs.

    Every run of whitespace (spaces, tabs, newlines) becomes one
    space and the ends are stripped, so re-wrapping or re-indenting a
    comment is not counted as an edit. Case and punctuation are
    *not* folded: changing either is a real edit and lowers the
    similarity. Non-string, non-``None`` input raises ``TypeError``
    rather than being silently stringified.
    """
    if text is None:
        return ""
    if not isinstance(text, str):
        raise TypeError(
            f"comment text must be str or None, got {type(text).__name__}"
        )
    return " ".join(text.split())


def edit_similarity(draft, final) -> float:
    """Similarity of a drafted comment to the teacher's final text.

    Returns a float in ``0.0..1.0``: the
    :class:`difflib.SequenceMatcher` ratio (``2*M/T`` over matching
    characters, ``autojunk=False`` so long comments are scored the
    same way as short ones) of the two texts after whitespace
    normalisation (strip + collapse whitespace runs; case and
    punctuation still count -- see :func:`_normalise`).

    Exact edge semantics:

    * ``None`` is treated as ``""`` for either argument.
    * Both empty (after normalisation): ``1.0`` -- nothing was
      drafted and nothing was kept, so there is no edit to measure.
    * Exactly one empty: ``0.0``.
    * Identical after normalisation: ``1.0`` (so a comment approved
      as-is, or only re-wrapped, scores 1.0).
    * Non-string, non-``None`` input raises ``TypeError``.

    This measures how much the teacher changed the text, not whether
    the draft or the final text was any good.
    """
    draft_norm = _normalise(draft)
    final_norm = _normalise(final)
    if not draft_norm and not final_norm:
        return 1.0
    if not draft_norm or not final_norm:
        return 0.0
    return difflib.SequenceMatcher(
        None, draft_norm, final_norm, autojunk=False
    ).ratio()


def _source_bucket(source) -> str:
    """Normalise a record's source to ``ai``/``template``/``other``."""
    if isinstance(source, str):
        normalised = source.strip().lower()
        if normalised in KNOWN_SOURCES:
            return normalised
    return OTHER_SOURCE


def _summarise_bucket(records: list) -> dict:
    """Counts, rates and median similarity for one bucket of records."""
    counts = {status: 0 for status in STATUSES}
    similarities = []
    for record in records:
        status = record["status"]
        counts[status] += 1
        # Similarity is only meaningful where a final text was kept:
        # approved/edited records whose final_text is non-empty after
        # normalisation. Rejected and pending records never enter
        # the median, and neither does an approved record with a
        # blank final text (there is nothing to compare against).
        if status in ("approved", "edited") and _normalise(
            record.get("final_text")
        ):
            similarities.append(
                edit_similarity(
                    record.get("draft_text"), record.get("final_text")
                )
            )
    decided = sum(counts[status] for status in DECIDED_STATUSES)

    def rate(status: str):
        # None, never 0.0, when nothing has been decided: "no data"
        # and "0% approved" are different claims.
        return counts[status] / decided if decided else None

    return {
        "total": len(records),
        "pending": counts["pending"],
        "approved": counts["approved"],
        "edited": counts["edited"],
        "rejected": counts["rejected"],
        "decided": decided,
        # Denominator of approval_rate/edit_rate/reject_rate, stated
        # explicitly so callers never have to guess it.
        "rate_denominator": decided,
        "approval_rate": rate("approved"),
        "edit_rate": rate("edited"),
        "reject_rate": rate("rejected"),
        # Median (mean of the two middle values for an even count)
        # over similarity_n records; None when similarity_n is 0.
        "median_similarity": (
            statistics.median(similarities) if similarities else None
        ),
        "similarity_n": len(similarities),
        "small_sample": decided < SMALL_SAMPLE_THRESHOLD,
        "small_sample_threshold": SMALL_SAMPLE_THRESHOLD,
    }


def summarise_comment_quality(records: Iterable[Mapping]) -> dict:
    """Summarise teacher decisions on drafted comments, by source.

    ``records`` is an iterable of mappings with keys:

    * ``source`` -- ``"ai"`` or ``"template"`` (case/whitespace
      insensitive). Any other value, or a missing/empty source, is
      bucketed under ``"other"``; unknown sources are never silently
      counted as AI or template.
    * ``status`` -- one of ``"pending"``, ``"approved"``,
      ``"edited"``, ``"rejected"``. Anything else (including a
      missing status) raises ``ValueError`` rather than being
      guessed at; a non-mapping record raises ``TypeError``.
    * ``draft_text`` -- the drafted comment (``None``/missing = "").
    * ``final_text`` -- the text the teacher kept (``None``/missing
      = ""). Only used for approved/edited records.

    No other keys are read, so student names or IDs in a record are
    ignored and never appear in the result.

    Returns::

        {"overall": {...}, "by_source": {"ai": {...},
                                          "template": {...}}}

    with an additional ``"other"`` entry in ``by_source`` only when
    at least one record had an unknown source. ``ai`` and
    ``template`` buckets are always present, even when empty, so
    callers can render both rows unconditionally. ``overall`` is
    computed from all records directly, not averaged from buckets.

    Each bucket is a dict with ``total``, ``pending``, ``approved``,
    ``edited``, ``rejected``, ``decided``
    (approved + edited + rejected), ``rate_denominator`` (equal to
    ``decided``), ``approval_rate`` / ``edit_rate`` / ``reject_rate``
    (fractions in ``0.0..1.0`` over ``decided``; ``None`` when
    ``decided`` is 0 -- never an invented 0%), ``median_similarity``
    (median :func:`edit_similarity` over approved+edited records
    with a non-empty ``final_text``; ``None`` when there are none),
    ``similarity_n`` (that median's denominator), ``small_sample``
    (``decided`` < 10) and ``small_sample_threshold`` (10).

    Rates are returned unrounded; formatting (percentages, decimal
    places) is the caller's job, and callers should always show the
    denominators alongside.
    """
    materialised = []
    for record in records:
        if not isinstance(record, Mapping):
            raise TypeError(
                "comment quality records must be mappings, got "
                f"{type(record).__name__}"
            )
        status = record.get("status")
        if status not in STATUSES:
            raise ValueError(
                f"status must be one of {STATUSES}, got {status!r}"
            )
        materialised.append(record)

    by_source_records = {source: [] for source in KNOWN_SOURCES}
    for record in materialised:
        bucket = _source_bucket(record.get("source"))
        by_source_records.setdefault(bucket, []).append(record)

    # Stable order: ai, template, then other (only if present).
    by_source = {
        source: _summarise_bucket(by_source_records[source])
        for source in KNOWN_SOURCES
    }
    if OTHER_SOURCE in by_source_records:
        by_source[OTHER_SOURCE] = _summarise_bucket(
            by_source_records[OTHER_SOURCE]
        )

    return {
        "overall": _summarise_bucket(materialised),
        "by_source": by_source,
    }
