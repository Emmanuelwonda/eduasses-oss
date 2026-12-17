"""v1.4: staff comment-quality analytics page.

Read-only. Summarises teacher decisions on drafted report comments
(approved as-is / edited / rejected / still pending) split by draft
source, using the framework-free core
(:func:`eduassess.comment_analytics.summarise_comment_quality`).

Honesty rules, mirrored in the template:

* Source is ``"template"`` only when the stored provider label is
  exactly ``"template"``; every other provider -- including the
  labelled ``mock`` provider used in demos/tests -- counts under
  ``"ai"``. Mock drafts therefore inflate the AI row in a demo, and
  the page says so.
* Rates are shown as percentages *with* their denominator
  (``n=`` decided), the median edit similarity with its own
  ``n=``, and buckets with fewer than 10 decided comments are
  labelled small sample. Nothing is shown as 0% when there is no
  data.
* Similarity measures how much teachers changed the text, not AI
  quality; the page states this rather than implying a verdict.
* No student names: the query reads only provider, status and the
  draft/final texts of ``CommentApproval`` rows, never joins to
  students, and the template renders aggregates only.

The coordinator wires ``comment-analytics/`` to
:func:`comment_quality_page` in ``urls.py``. This module imports the
shared ``staff_required`` decorator from ``.views``; ``views`` does
not import this module, so there is no import cycle.
"""
from __future__ import annotations

from django.shortcuts import render

from eduassess.comment_analytics import summarise_comment_quality

from .models import CommentApproval
from .views import staff_required

__all__ = ["comment_quality_page", "comment_quality_summary"]

_SOURCE_LABELS = {
    "ai": "AI drafts (incl. mock provider)",
    "template": "Template drafts (not AI)",
    "other": "Other / unknown source",
}


def comment_quality_summary(term: str = "", session: str = "") -> dict:
    """Core summary dict for the given optional term/session filter.

    Empty ``term``/``session`` means "all" (no filter on that axis);
    a non-empty value filters exactly. Records are built from
    ``CommentApproval`` rows only -- provider, status, draft and
    final text -- so no student identifier ever enters the summary.
    """
    approvals = CommentApproval.objects.all()
    if term:
        approvals = approvals.filter(term=term)
    if session:
        approvals = approvals.filter(session=session)
    records = [
        {
            "source": "template" if provider == "template" else "ai",
            "status": status,
            "draft_text": suggestion_text,
            "final_text": approved_text,
        }
        for provider, status, suggestion_text, approved_text in (
            approvals.values_list(
                "provider", "status", "suggestion_text", "approved_text"
            )
        )
    ]
    return summarise_comment_quality(records)


def _percent(rate, count: int, denominator: int) -> str:
    """``"62.5% (5/8)"``, or an honest no-data label when undecided."""
    if rate is None:
        return f"No decided comments yet (n={denominator})"
    return f"{rate * 100:.1f}% ({count}/{denominator})"


def _display_row(label: str, bucket: dict) -> dict:
    """One table row: raw bucket plus pre-formatted rate strings."""
    decided = bucket["decided"]
    median = bucket["median_similarity"]
    return {
        "label": label,
        "bucket": bucket,
        "approval_display": _percent(
            bucket["approval_rate"], bucket["approved"], decided
        ),
        "edit_display": _percent(
            bucket["edit_rate"], bucket["edited"], decided
        ),
        "reject_display": _percent(
            bucket["reject_rate"], bucket["rejected"], decided
        ),
        "median_display": (
            f"{median:.2f} (n={bucket['similarity_n']})"
            if median is not None
            else f"No kept comments with final text (n={bucket['similarity_n']})"
        ),
    }


@staff_required
def comment_quality_page(request):
    """Staff-only comment-quality table, by source plus overall.

    Optional ``?term=&session=`` GET filters; blank means all
    terms/sessions. Writes nothing.
    """
    term = (request.GET.get("term") or "").strip()
    session = (request.GET.get("session") or "").strip()
    summary = comment_quality_summary(term=term, session=session)
    rows = [
        _display_row(_SOURCE_LABELS.get(source, source), bucket)
        for source, bucket in summary["by_source"].items()
    ]
    rows.append(_display_row("Overall (all sources)", summary["overall"]))
    return render(
        request,
        "eduassess_django/comment_analytics.html",
        {
            "term": term,
            "session": session,
            "summary": summary,
            "rows": rows,
        },
    )
