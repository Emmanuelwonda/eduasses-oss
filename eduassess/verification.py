"""Report-card verification codes (``EA-XXXX-XXXX-XXXX``).

A verification code is a short, human-transcribable checksum over the
facts printed on a report card: the student ID, term, session, each
subject's total and grade, and the average. A school (or a parent, or
an employer) holding the school's own records can recompute the code
from those records and compare it with the code printed on the card
they were handed; if a score, the term, or the student ID on the card
was altered after printing, the codes will not match.

What is *not* in the code: the student's name, class and position.
Name and class are excluded so the code itself carries no more
personal data than the ID already printed on the card; position is
excluded deliberately, because a student's position can legitimately
change when a classmate's result is corrected without anything on
*this* student's card being wrong -- a position change does not change
the code, and that is by design.

Honesty about strength
----------------------
Without a ``secret`` the code is plain SHA-256 over a canonical
payload. That detects alteration only when the verifier recomputes
from trusted records: anyone can compute an unsecreted code, so it is
a tamper-evident checksum, not a signature, and it must not be sold
as proof of authenticity on its own. With a ``secret`` (a non-empty
``str`` or ``bytes`` kept private by the school, e.g. in an
environment variable -- never printed, never stored next to the
cards) the code is HMAC-SHA256, and only a holder of the secret can
mint a valid code. Either way the printed code carries 60 bits of the
digest (12 symbols from a 32-symbol alphabet), which is ample for
detecting altered cards but is not a password and must not be used
as one (for example as a login or access token).

The alphabet is Crockford-style base32 --
``0123456789ABCDEFGHJKMNPQRSTVWXYZ`` -- excluding ``I``, ``L``, ``O``
and ``U`` so a code read over the phone or copied by hand is hard to
misread. :func:`normalize_verification_code` accepts the code in
lowercase, with spaces or hyphens between the groups (or none), and
with or without the ``EA`` prefix, and returns the canonical grouped
form; anything else returns ``None``.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import re

from .gradebook import StudentResult

# Crockford base32: digits plus letters excluding I, L, O, U.
VERIFICATION_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"

_CODE_PREFIX = "EA"
_CODE_SYMBOLS = 12  # 12 * 5 bits = 60 bits of digest
_PAYLOAD_VERSION = "eduassess-verification/v1"

_GROUP = f"[{VERIFICATION_ALPHABET}]{{4}}"
_CODE_RE = re.compile(
    rf"^(?:{_CODE_PREFIX}[-\s]?)?({_GROUP})[-\s]?({_GROUP})[-\s]?({_GROUP})$"
)


def _canonical_number(value: float, label: str) -> str:
    """Stable string form of a score: ``82.0`` and ``82`` agree.

    Totals/averages are rounded to two decimals by the gradebook, but
    a hand-built result may carry more; ten decimal places keeps any
    real difference while absorbing binary-float noise, so the same
    printed score always produces the same code.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a number, got {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{label} must be finite, got {value!r}")
    text = f"{number:.10f}".rstrip("0").rstrip(".")
    return text if text not in ("", "-0") else "0"


def _resolve_period(value: str | None, fallback: str, label: str) -> str:
    """Explicit argument wins (even ``""``); ``None`` uses the result."""
    if value is None:
        value = fallback or ""
    if not isinstance(value, str):
        raise TypeError(f"{label} must be a string or None")
    return value


def _secret_bytes(secret: str | bytes | None) -> bytes | None:
    if secret is None:
        return None
    if isinstance(secret, str):
        secret = secret.encode("utf-8")
    if not isinstance(secret, bytes):
        raise TypeError("secret must be a string, bytes or None")
    if not secret:
        raise ValueError(
            "secret must not be empty; pass None for an unsecreted "
            "checksum code"
        )
    return secret


def _canonical_payload(result: StudentResult, term: str | None,
                       session: str | None) -> bytes:
    subjects = sorted(
        (
            [s.subject,
             _canonical_number(s.total, f"total for {s.subject}"),
             s.grade]
            for s in result.subjects
        ),
        key=lambda row: (row[0], float(row[1]), row[2]),
    )
    payload = {
        "version": _PAYLOAD_VERSION,
        "student_id": result.student_id,
        "term": _resolve_period(term, getattr(result, "term", ""), "term"),
        "session": _resolve_period(
            session, getattr(result, "session", ""), "session"
        ),
        "subjects": subjects,
        "average": _canonical_number(result.average, "average"),
    }
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def verification_code_for_result(
    result: StudentResult,
    *,
    term: str | None = None,
    session: str | None = None,
    secret: str | bytes | None = None,
) -> str:
    """Return the ``EA-XXXX-XXXX-XXXX`` code for ``result``.

    ``term``/``session`` default to the result's own values; pass them
    explicitly when the card prints a term/session that differs from
    the stored result. ``secret=None`` gives the unsecreted SHA-256
    checksum; a non-empty ``str``/``bytes`` secret gives HMAC-SHA256
    (a ``str`` secret is UTF-8 encoded, so ``"abc"`` and ``b"abc"``
    produce the same code). Deterministic: identical facts always
    produce the identical code, regardless of subject order, name,
    class or position.
    """
    payload = _canonical_payload(result, term, session)
    key = _secret_bytes(secret)
    if key is None:
        digest = hashlib.sha256(payload).digest()
    else:
        digest = hmac.new(key, payload, hashlib.sha256).digest()
    # First 60 bits of the digest, most significant symbol first.
    value = int.from_bytes(digest[:8], "big") >> 4
    symbols = []
    for _ in range(_CODE_SYMBOLS):
        value, remainder = divmod(value, len(VERIFICATION_ALPHABET))
        symbols.append(VERIFICATION_ALPHABET[remainder])
    code = "".join(reversed(symbols))
    return (
        f"{_CODE_PREFIX}-{code[0:4]}-{code[4:8]}-{code[8:12]}"
    )


def normalize_verification_code(code: object) -> str | None:
    """Canonical ``EA-XXXX-XXXX-XXXX`` form of ``code``, or ``None``.

    Accepts lowercase, spaces or hyphens between groups (or no
    separators at all), and an optional ``EA`` prefix. Anything else
    -- wrong length, characters outside the alphabet (including the
    excluded ``I``/``L``/``O``/``U``), other punctuation, a non-string
    -- is malformed and returns ``None`` rather than raising, so a
    verification form can treat every bad input the same way.
    """
    if not isinstance(code, str):
        return None
    match = _CODE_RE.match(code.strip().upper())
    if match is None:
        return None
    return f"{_CODE_PREFIX}-{match.group(1)}-{match.group(2)}-{match.group(3)}"


def verify_report_code(
    result: StudentResult,
    code: object,
    *,
    term: str | None = None,
    session: str | None = None,
    secret: str | bytes | None = None,
) -> bool:
    """True iff ``code`` is the verification code for ``result``.

    A malformed code returns ``False`` (never raises). Comparison uses
    :func:`hmac.compare_digest`. ``term``/``session``/``secret`` must
    match the values the code was minted with.
    """
    normalized = normalize_verification_code(code)
    if normalized is None:
        return False
    expected = verification_code_for_result(
        result, term=term, session=session, secret=secret
    )
    return hmac.compare_digest(normalized, expected)


def _resolve_printed_code(
    result: StudentResult,
    verification_code: str | bool | None,
    *,
    term: str | None = None,
    session: str | None = None,
) -> str | None:
    """Shared renderer semantics for the ``verification_code`` kwarg.

    ``None`` auto-computes the unsecreted code; an explicit string is
    printed as given (stripped); ``False`` or an empty/whitespace
    string disables the line entirely. Anything else (including
    ``True``) is a ``TypeError`` -- a caller who meant "yes, print a
    code" should pass ``None`` and get the real one.
    """
    if verification_code is None:
        return verification_code_for_result(
            result, term=term, session=session
        )
    if verification_code is False:
        return None
    if isinstance(verification_code, str):
        return verification_code.strip() or None
    raise TypeError(
        "verification_code must be None (auto-compute), a string to "
        "print, or False/'' to disable the verification line"
    )
