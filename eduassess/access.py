"""Access and presentation helpers for EduAssess OSS (v0.6).

Framework-free, standard-library-only helpers shared by the core package
and host applications (for example the Django layer):

- bearer-style tokens: generate, hash at rest, expire, revoke, compare;
- list pagination and case-insensitive search over result records;
- honest "report is ready" notification templates (email/SMS/WhatsApp);
- an accessible inline SVG bar chart with no external assets.

Security notes: raw tokens are returned to the caller exactly once (by
:func:`generate_token`); only their SHA-256 hash should be stored. Hash
comparison is constant-time. Nothing here performs network access or
sends a notification -- rendering a template is all this module does.
"""
from __future__ import annotations

import hashlib
import hmac
import html
import math
import re
import secrets
from datetime import datetime, timedelta
from typing import Any, Iterable, Mapping, Sequence

__all__ = [
    "hash_token",
    "generate_token",
    "token_expiry",
    "is_token_valid",
    "tokens_match",
    "paginate",
    "search_filter",
    "render_notification_template",
    "svg_bar_chart",
]

#: Entropy for generated tokens: 32 random bytes (256 bits), urlsafe-encoded.
_TOKEN_ENTROPY_BYTES = 32

_PREFIX_RE = re.compile(r"^[A-Za-z0-9_-]*$")

#: Record fields searched by :func:`search_filter`, in priority order.
_SEARCH_FIELDS = ("student_id", "full_name", "name", "class_name")

_CHANNELS = ("email", "sms", "whatsapp")


# --------------------------------------------------------------------------
# Tokens
# --------------------------------------------------------------------------

def hash_token(raw: str) -> str:
    """Return the SHA-256 hex digest of a raw token, for storage at rest.

    The digest is never equal to the raw token and cannot be reversed to
    recover it. Raises ``ValueError`` for an empty token and ``TypeError``
    for a non-string token, so a programming error fails loudly instead
    of silently hashing a placeholder.
    """
    if not isinstance(raw, str):
        raise TypeError("raw token must be a string")
    if not raw:
        raise ValueError("raw token must not be empty")
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def generate_token(prefix: str = "") -> str:
    """Generate a fresh random token, optionally with a readable prefix.

    Uses :mod:`secrets` with 32 bytes (256 bits) of entropy, urlsafe
    encoded. ``prefix`` is a short label such as ``"gdl_"`` (guardian
    download link) or ``"eak_"`` (external API key) so a leaked token's
    purpose is recognisable; it adds no security and is part of the raw
    token that gets hashed. Only letters, digits, ``_`` and ``-`` are
    allowed in the prefix. The raw token is shown to its owner once;
    store only :func:`hash_token` of it.
    """
    if not isinstance(prefix, str):
        raise TypeError("token prefix must be a string")
    if not _PREFIX_RE.match(prefix):
        raise ValueError(
            "token prefix may only contain letters, digits, '_' and '-'")
    return prefix + secrets.token_urlsafe(_TOKEN_ENTROPY_BYTES)


def _require_aware(value: datetime, name: str) -> datetime:
    """Return ``value`` if it is a timezone-aware datetime, else raise."""
    if not isinstance(value, datetime):
        raise TypeError(f"{name} must be a datetime")
    if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value


def token_expiry(now: datetime, days: int) -> datetime:
    """Return the expiry instant ``days`` after ``now``.

    ``now`` must be timezone-aware and ``days`` an integer in 1..365, so
    a token always has a bounded, unambiguous lifetime.
    """
    _require_aware(now, "now")
    if isinstance(days, bool) or not isinstance(days, int):
        raise ValueError("days must be an integer in 1..365")
    if not 1 <= days <= 365:
        raise ValueError("days must be in 1..365")
    return now + timedelta(days=days)


def is_token_valid(expires_at: datetime | None,
                   revoked_at: datetime | None,
                   now: datetime) -> bool:
    """Return whether a token is usable at ``now``.

    A token is valid only while it is not revoked and ``now`` is strictly
    before ``expires_at`` (the expiry instant itself is already invalid).
    Any recorded ``revoked_at`` invalidates the token, even one stamped
    slightly in the future by clock skew -- revocation is never deferred.
    ``expires_at=None`` means the token does not expire. All datetimes
    supplied must be timezone-aware; a naive datetime raises
    ``ValueError`` rather than being guessed at.
    """
    _require_aware(now, "now")
    if expires_at is not None:
        _require_aware(expires_at, "expires_at")
    if revoked_at is not None:
        _require_aware(revoked_at, "revoked_at")
        return False
    if expires_at is not None and now >= expires_at:
        return False
    return True


def tokens_match(raw: str, stored_hash: str) -> bool:
    """Constant-time check of a presented token against its stored hash.

    Returns ``False`` (never raises) for empty or malformed input, so an
    attacker-supplied value cannot turn authentication into an error
    path. The comparison itself uses :func:`hmac.compare_digest`.
    """
    if not isinstance(raw, str) or not raw:
        return False
    if not isinstance(stored_hash, str) or not stored_hash.strip():
        return False
    candidate = hash_token(raw)
    return hmac.compare_digest(candidate, stored_hash.strip().lower())


# --------------------------------------------------------------------------
# Pagination and search
# --------------------------------------------------------------------------

def _coerce_page_number(value: Any, name: str) -> int:
    """Accept an int (or digit string, as from a query string) page value."""
    if isinstance(value, bool):
        raise ValueError(f"{name} must be an integer")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if re.fullmatch(r"[+-]?\d+", text):
            return int(text)
    raise ValueError(f"{name} must be an integer")


def paginate(items: Sequence[Any] | Iterable[Any], page: int = 1,
             per_page: int = 20) -> dict[str, Any]:
    """Return one page of ``items`` plus pagination metadata.

    The result dict has ``results``, ``page``, ``per_page``, ``total``,
    ``total_pages``, ``has_next`` and ``has_previous``. ``per_page`` is
    clamped to 1..100 and ``page`` to at least 1 (non-integer values
    raise ``ValueError``; digit strings such as ``"2"`` are accepted).
    Asking for a page beyond the end returns empty ``results`` with the
    correct metadata rather than raising, so a stale bookmark degrades
    gracefully. An empty collection has ``total_pages == 0``.
    """
    page = max(1, _coerce_page_number(page, "page"))
    per_page = min(100, max(1, _coerce_page_number(per_page, "per_page")))
    materialised = list(items)
    total = len(materialised)
    total_pages = math.ceil(total / per_page) if total else 0
    start = (page - 1) * per_page
    results = materialised[start:start + per_page]
    return {
        "results": results,
        "page": page,
        "per_page": per_page,
        "total": total,
        "total_pages": total_pages,
        "has_next": page < total_pages,
        "has_previous": page > 1,
    }


def _field_value(record: Any, field: str) -> Any:
    """Read ``field`` from a mapping or an object, ``None`` if absent."""
    if isinstance(record, Mapping):
        return record.get(field)
    return getattr(record, field, None)


def search_filter(results: Iterable[Any], query: str | None) -> list[Any]:
    """Filter records by a case-insensitive substring search.

    A record matches when ``query`` appears in its ``student_id``,
    ``full_name``, ``name`` or ``class_name`` (dict keys or object
    attributes; non-string values such as numeric ids are compared as
    text). An empty, whitespace-only or ``None`` query returns every
    record. Input order is preserved and the input is not mutated.
    """
    records = list(results)
    if query is None:
        return records
    needle = str(query).strip().casefold()
    if not needle:
        return records
    matched = []
    for record in records:
        for field in _SEARCH_FIELDS:
            value = _field_value(record, field)
            if value is not None and needle in str(value).casefold():
                matched.append(record)
                break
    return matched


# --------------------------------------------------------------------------
# Notification templates
# --------------------------------------------------------------------------

def render_notification_template(channel: str, student_name: str, term: str,
                                 session: str, school_name: str,
                                 report_url: str = "") -> tuple[str, str]:
    """Render an honest "report is ready" notification as (subject, body).

    ``channel`` must be ``"email"``, ``"sms"`` or ``"whatsapp"``
    (case-insensitive). Email gets a subject and a short body; SMS and
    WhatsApp get an empty subject and a single short body line. The
    wording only says the report is ready -- it never invents or leaks
    scores, grades or positions. ``report_url`` is included verbatim
    when supplied and omitted when empty. This function only renders
    text; sending is the host application's job.
    """
    if not isinstance(channel, str) or channel.strip().lower() not in _CHANNELS:
        raise ValueError(
            f"channel must be one of {', '.join(_CHANNELS)}")
    channel = channel.strip().lower()
    fields = {
        "student_name": student_name,
        "term": term,
        "session": session,
        "school_name": school_name,
    }
    cleaned: dict[str, str] = {}
    for name, value in fields.items():
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} must not be empty")
        cleaned[name] = value.strip()
    url = report_url.strip() if isinstance(report_url, str) else ""
    student = cleaned["student_name"]
    period = f"{cleaned['term']} {cleaned['session']}"
    school = cleaned["school_name"]

    if channel == "email":
        subject = f"{school}: {student}'s {period} report is ready"
        lines = [
            "Hello,",
            "",
            f"The {period} report for {student} at {school} is ready.",
        ]
        if url:
            lines += ["", f"View the report: {url}"]
        lines += ["", f"Thank you,", school]
        return subject, "\n".join(lines)

    # sms / whatsapp: one short line, no subject.
    body = f"{school}: {student}'s {period} report is ready."
    if url:
        body += f" View it here: {url}"
    return "", body


# --------------------------------------------------------------------------
# SVG bar chart
# --------------------------------------------------------------------------

def _format_value(value: float) -> str:
    """Format a chart value without a trailing ``.0`` (72.0 -> '72')."""
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return text or "0"


def svg_bar_chart(data: Sequence[tuple[str, float]], title: str) -> str:
    """Render ``data`` as an accessible inline SVG bar chart string.

    ``data`` is a list of ``(label, value)`` pairs with values in
    0..100 (for example subject averages); out-of-range values are
    clamped to 0..100 and non-numeric or non-finite values raise
    ``ValueError``. The SVG carries ``role="img"``, an ``aria-label``
    summarising every bar, and a ``<title>`` element; all labels are
    HTML-escaped and there are no external assets, scripts or links, so
    the string is safe to inline in a report page. An empty ``data``
    list renders the titled chart with a "No data" note.
    """
    chart_title = title.strip() if isinstance(title, str) else ""
    if not chart_title:
        chart_title = "Bar chart"

    bars: list[tuple[str, float]] = []
    for entry in data:
        try:
            label, value = entry
        except (TypeError, ValueError) as exc:
            raise ValueError(
                "data entries must be (label, value) pairs") from exc
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"chart value for {label!r} must be a number")
        if not math.isfinite(value):
            raise ValueError(f"chart value for {label!r} must be finite")
        bars.append((str(label), min(100.0, max(0.0, float(value)))))

    if bars:
        summary = ", ".join(
            f"{label}: {_format_value(value)}" for label, value in bars)
        aria_label = f"{chart_title}. {summary}"
    else:
        aria_label = f"{chart_title}. No data"

    # Layout: fixed plot height, bars share the width evenly.
    width = max(320, 80 * len(bars) + 40)
    height = 260
    plot_top, plot_bottom = 36, 216
    plot_height = plot_bottom - plot_top
    slot = (width - 40) / len(bars) if bars else 0
    bar_width = min(56.0, slot * 0.6) if bars else 0

    parts = [
        f'<svg width="{width}" '
        f'height="{height}" viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="{html.escape(aria_label, quote=True)}">',
        f"<title>{html.escape(chart_title)}</title>",
        f'<text x="{width / 2:.0f}" y="22" text-anchor="middle" '
        f'font-family="sans-serif" font-size="15" font-weight="bold">'
        f"{html.escape(chart_title)}</text>",
        # Axis line.
        f'<line x1="20" y1="{plot_bottom}" x2="{width - 20}" '
        f'y2="{plot_bottom}" stroke="#999999" stroke-width="1"/>',
    ]
    if not bars:
        parts.append(
            f'<text x="{width / 2:.0f}" y="{(plot_top + plot_bottom) / 2:.0f}" '
            f'text-anchor="middle" font-family="sans-serif" font-size="13" '
            f'fill="#666666">No data</text>')
    for index, (label, value) in enumerate(bars):
        centre = 20 + slot * index + slot / 2
        bar_height = plot_height * value / 100.0
        y = plot_bottom - bar_height
        parts.append(
            f'<rect x="{centre - bar_width / 2:.1f}" y="{y:.1f}" '
            f'width="{bar_width:.1f}" height="{bar_height:.1f}" '
            f'fill="#2563eb"/>')
        parts.append(
            f'<text x="{centre:.1f}" y="{max(y - 6, 12):.1f}" '
            f'text-anchor="middle" font-family="sans-serif" '
            f'font-size="12">{_format_value(value)}</text>')
        parts.append(
            f'<text x="{centre:.1f}" y="{plot_bottom + 18}" '
            f'text-anchor="middle" font-family="sans-serif" '
            f'font-size="12">{html.escape(label)}</text>')
    parts.append("</svg>")
    return "\n".join(parts)
