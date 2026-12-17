"""Zero-dependency security helpers for the EduAssess core.

Everything here uses only the Python standard library, like the rest of
the core package. These helpers are deliberately small and explicit so
the Django layer (and host applications) can reuse the same guards
instead of re-implementing them:

- :func:`escape_csv_cell` -- spreadsheet formula-injection escaping for
  CSV exports.
- :func:`safe_filename` -- flatten an untrusted name into a single safe
  filename component (no path traversal, no hidden/reserved names).
- :func:`check_upload_size` and the ``DEFAULT_MAX_*`` constants --
  upload / archive / bulk-export size limits.
- :func:`validate_zip_entries` -- reject hostile ZIP entry lists
  (traversal, absolute paths, symlinks, duplicates, zip bombs) before
  anything is extracted or parsed.
- :func:`redact_text` / :class:`RedactingFilter` -- keep API keys,
  passwords and guardian-link tokens out of logs.
- :class:`FixedWindowRateLimiter` -- in-memory fixed-window rate
  limiting with an injectable clock (single-process; see its docstring).
- :func:`retention_cutoff` -- validated "purge everything older than"
  cutoff computation for retention jobs.
"""
from __future__ import annotations

import logging
import math
import re
import threading
import time
from collections.abc import Hashable, Iterable
from datetime import datetime, timedelta, timezone
from typing import NamedTuple

__all__ = [
    "CSV_FORMULA_TRIGGERS",
    "DEFAULT_MAX_BULK_PDFS",
    "DEFAULT_MAX_BULK_TOTAL_BYTES",
    "DEFAULT_MAX_UPLOAD_BYTES",
    "DEFAULT_MAX_ZIP_ENTRIES",
    "DEFAULT_MAX_ZIP_ENTRY_BYTES",
    "DEFAULT_MAX_ZIP_RATIO",
    "DEFAULT_MAX_ZIP_TOTAL_BYTES",
    "REDACTED",
    "FixedWindowRateLimiter",
    "RateLimitResult",
    "RateLimiter",
    "RedactingFilter",
    "check_upload_size",
    "escape_csv_cell",
    "escape_csv_row",
    "redact_text",
    "retention_cutoff",
    "safe_filename",
    "validate_zip_entries",
]

# ---------------------------------------------------------------------------
# Limits (defaults; host applications may tighten them via settings)
# ---------------------------------------------------------------------------

#: Default cap for a single uploaded file (CSV/XLSX import): 5 MiB.
#: The Django layer exposes this as ``EDUASSESS_MAX_UPLOAD_BYTES``.
DEFAULT_MAX_UPLOAD_BYTES = 5 * 1024 * 1024
#: Default cap on the number of entries in an uploaded ZIP/XLSX archive.
DEFAULT_MAX_ZIP_ENTRIES = 1_000
#: Default cap on the total uncompressed size of a ZIP/XLSX archive.
DEFAULT_MAX_ZIP_TOTAL_BYTES = 50 * 1024 * 1024
#: Default cap on one ZIP entry's uncompressed size.
DEFAULT_MAX_ZIP_ENTRY_BYTES = 25 * 1024 * 1024
#: Default cap on an entry's uncompressed/compressed ratio (zip bombs).
DEFAULT_MAX_ZIP_RATIO = 100
#: Default cap on PDFs in one bulk report-card ZIP.
DEFAULT_MAX_BULK_PDFS = 500
#: Default cap on the total uncompressed PDF bytes in one bulk ZIP.
DEFAULT_MAX_BULK_TOTAL_BYTES = 100 * 1024 * 1024

#: Replacement marker used by :func:`redact_text`.
REDACTED = "[REDACTED]"


def _validate_limit(value, name: str, *, allow_none: bool = False):
    """Return ``value`` if it is a positive int limit, else raise."""
    if value is None and allow_none:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer, got {value!r}")
    return value


# ---------------------------------------------------------------------------
# CSV formula injection
# ---------------------------------------------------------------------------

#: First characters that make a spreadsheet treat a cell as a formula
#: (or, for ``|``/``%``, as DDE / a formula in some spreadsheet apps).
CSV_FORMULA_TRIGGERS = frozenset("=+-@|%")

# Characters spreadsheets may skip before deciding a cell is a formula:
# spaces, tabs, carriage returns / newlines and a stray byte-order mark.
_CSV_LEADING_SKIP = " \t\r\n\ufeff"


def escape_csv_cell(value):
    """Escape one CSV cell against spreadsheet formula injection.

    If ``value`` is a string whose first non-space/tab/CR/LF character
    is one of ``= + - @ | %``, a single quote is prefixed so spreadsheet
    applications display the cell as text instead of evaluating it as a
    formula (e.g. ``=2+5+cmd|...`` or ``@SUM(...)``). Leading tabs and
    carriage returns before the trigger are handled the same way, since
    spreadsheets strip them before parsing.

    Only strings that actually start (after that skipped whitespace)
    with a trigger are changed; ordinary names, subjects and grades are
    returned byte-for-byte identical, so normal exports round-trip
    exactly. A trigger-leading value that is exported and re-imported
    gains the protective leading quote -- that is intentional, and is
    documented in ``docs/privacy-and-retention.md``.

    Non-string values (numbers, ``None``, booleans, ...) are returned
    unchanged, as the same object: pass numbers as numbers, not as
    strings, if they must stay numeric (the string ``"-5"`` is escaped,
    the number ``-5`` is not).
    """
    if not isinstance(value, str):
        return value
    stripped = value.lstrip(_CSV_LEADING_SKIP)
    if stripped and stripped[0] in CSV_FORMULA_TRIGGERS:
        return "'" + value
    return value


def escape_csv_row(row: Iterable) -> list:
    """Apply :func:`escape_csv_cell` to every cell in ``row``."""
    return [escape_csv_cell(cell) for cell in row]


# ---------------------------------------------------------------------------
# Safe filenames
# ---------------------------------------------------------------------------

# Windows device names: a file called ``CON.txt`` (or ``con``) cannot be
# created on Windows and confuses some extraction tools.
_RESERVED_STEMS = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)

# Bidirectional/format controls can disguise a filename's real extension
# (e.g. "report\u202egnp.exe"); strip them outright.
_FORMAT_CONTROLS = frozenset(
    "\ufeff\u200b\u200c\u200d\u2060"
    "\u202a\u202b\u202c\u202d\u202e"
    "\u2066\u2067\u2068\u2069"
)

_UNDERSCORE_RUN = re.compile(r"_+")
_DOT_RUN = re.compile(r"\.+")
# A name that is only an extension (".pdf") has no stem to keep; it
# falls back instead of becoming a file literally called "pdf". A
# hidden name that is not a known extension (".gitignore") keeps its
# stem once the leading dot is stripped.
_KNOWN_EXTENSIONS = frozenset({
    "csv", "doc", "docx", "exe", "gif", "html", "jpeg", "jpg", "json",
    "md", "pdf", "png", "ppt", "pptx", "py", "sh", "txt", "xls",
    "xlsx", "xml", "zip",
})
_EXTENSION_ONLY = re.compile(r"\.([A-Za-z0-9]{1,10})")


def _clean_filename(name: str, max_length: int) -> str:
    """Sanitize ``name``; returns ``""`` if nothing usable remains."""
    extension_only = _EXTENSION_ONLY.fullmatch(name.strip())
    if extension_only and extension_only.group(1).lower() \
            in _KNOWN_EXTENSIONS:
        return ""
    chars = []
    for char in name:
        if char in _FORMAT_CONTROLS or ord(char) < 0x20 or ord(char) == 0x7F:
            continue  # control/format characters are dropped, not kept
        if char.isalnum() or char in "._-":
            chars.append(char)
        else:
            # Path separators, whitespace and shell/glob punctuation all
            # flatten to "_": "a/b.txt" -> "a_b.txt", never a path.
            chars.append("_")
    cleaned = _DOT_RUN.sub(".", _UNDERSCORE_RUN.sub("_", "".join(chars)))
    # "!!!.pdf" cleans to "_.pdf": still extension-only, still no stem.
    probe = _EXTENSION_ONLY.fullmatch(cleaned.strip("_-"))
    if probe and probe.group(1).lower() in _KNOWN_EXTENSIONS:
        return ""
    # No hidden files, no leading/trailing dots, underscores or hyphens
    # (trailing dots/spaces are also stripped by Windows).
    cleaned = cleaned.strip("._-")
    if not cleaned:
        return ""

    stem, dot, extension = cleaned.rpartition(".")
    if not dot or not stem or not (1 <= len(extension) <= 10) \
            or not extension.isalnum():
        stem, extension = cleaned, ""
    else:
        extension = extension.lower()
    stem = stem.strip("._-")
    if not stem:
        return ""
    if stem.split(".", 1)[0].upper() in _RESERVED_STEMS:
        stem = "_" + stem

    if extension:
        room = max_length - len(extension) - 1
        if len(stem) > room:
            stem = stem[:room].rstrip("._-")
            if not stem:
                return ""
        return f"{stem}.{extension}"
    return stem[:max_length].rstrip("._-")


def safe_filename(name, fallback: str = "file", max_length: int = 120) -> str:
    """Return ``name`` flattened to one safe filename component.

    Path separators (``/`` and ``\\``), control/format characters,
    whitespace and other punctuation become ``_`` (runs collapse to one
    ``_``); leading dots are stripped so the result is never a hidden
    file or a ``..`` traversal step; Windows reserved device names
    (``CON``, ``NUL``, ``COM1`` ...) get a ``_`` prefix; a short final
    extension is preserved (lowercased) when truncating to
    ``max_length`` characters. Unicode letters/digits are kept.

    Examples: ``"../../etc/passwd.pdf"`` -> ``"etc_passwd.pdf"``,
    ``"my report (final).PDF"`` -> ``"my_report_final.pdf"``,
    ``"!!!"`` -> the (itself sanitized) ``fallback``.

    ``name`` may be ``None`` or a non-string, which is treated as empty
    (``str()`` is applied to non-``None`` values). If nothing usable
    remains -- or ``fallback`` is unusable too -- ``"file"`` is used, so
    the result is always a non-empty single component with no path
    separator. ``max_length`` must be an int of at least 8.
    """
    if isinstance(max_length, bool) or not isinstance(max_length, int) \
            or max_length < 8:
        raise ValueError(
            f"max_length must be an integer of at least 8, got {max_length!r}"
        )
    cleaned = _clean_filename("" if name is None else str(name), max_length)
    if cleaned:
        return cleaned
    cleaned_fallback = _clean_filename(
        "" if fallback is None else str(fallback), max_length
    )
    return cleaned_fallback or "file"


# ---------------------------------------------------------------------------
# Upload size limits
# ---------------------------------------------------------------------------


def check_upload_size(size, max_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
                      label: str = "upload") -> int:
    """Validate an uploaded file's size; return it if acceptable.

    Raises ``ValueError`` with a clear message when ``size`` exceeds
    ``max_bytes``, and for nonsensical inputs (negative/non-integer
    sizes, a non-positive limit, an empty label) so a misconfigured
    limit fails loudly instead of silently allowing everything.
    """
    _validate_limit(max_bytes, "max_bytes")
    if not isinstance(label, str) or not label.strip():
        raise ValueError(f"label must be a non-empty string, got {label!r}")
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        raise ValueError(
            f"{label} size must be a non-negative integer number of "
            f"bytes, got {size!r}"
        )
    if size > max_bytes:
        raise ValueError(
            f"{label} is too large: {size} bytes exceeds the limit of "
            f"{max_bytes} bytes"
        )
    return size


# ---------------------------------------------------------------------------
# ZIP entry guards
# ---------------------------------------------------------------------------

# Only apply the compression-ratio heuristic to entries at least this
# large uncompressed: tiny entries can legitimately compress extremely
# well (a few hundred repeated bytes), a multi-megabyte one cannot.
_ZIP_RATIO_MIN_ENTRY_BYTES = 64 * 1024

_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")


def _zip_entry_parts(entry):
    """Normalize one entry to ``(name, size, compress_size, external_attr)``.

    Accepts a :class:`zipfile.ZipInfo`-like object (``filename`` /
    ``file_size`` / ``compress_size`` attributes), a mapping with
    ``name``/``size`` (or ``filename``/``file_size``) keys, or a tuple
    ``(name, size)`` / ``(name, size, compress_size)``.
    """
    if hasattr(entry, "filename"):
        return (
            entry.filename,
            getattr(entry, "file_size", None),
            getattr(entry, "compress_size", None),
            getattr(entry, "external_attr", 0) or 0,
        )
    if isinstance(entry, dict):
        return (
            entry.get("name", entry.get("filename")),
            entry.get("size", entry.get("file_size")),
            entry.get("compress_size"),
            entry.get("external_attr", 0) or 0,
        )
    if isinstance(entry, (tuple, list)) and len(entry) in (2, 3):
        name, size = entry[0], entry[1]
        compress_size = entry[2] if len(entry) == 3 else None
        return name, size, compress_size, 0
    raise ValueError(f"unsupported ZIP entry description: {entry!r}")


def validate_zip_entries(infos, max_entries: int | None = DEFAULT_MAX_ZIP_ENTRIES,
                         max_total: int | None = DEFAULT_MAX_ZIP_TOTAL_BYTES,
                         max_entry: int | None = DEFAULT_MAX_ZIP_ENTRY_BYTES,
                         max_ratio: int | None = DEFAULT_MAX_ZIP_RATIO) -> int:
    """Validate a ZIP archive's entry list before reading/extracting it.

    ``infos`` is an iterable of ``ZipInfo``-like objects or
    ``(name, size)`` / ``(name, size, compress_size)`` tuples (see
    :func:`_zip_entry_parts`). Returns the total uncompressed size in
    bytes when the archive is acceptable.

    Raises ``ValueError`` naming the offending entry when an entry:

    - has an absolute path (``/x``, ``C:\\x``, UNC), a ``..`` component,
      a backslash separator, control characters, or an empty name
      (zip-slip / path traversal);
    - is a Unix symlink (extraction could then write through it);
    - duplicates another entry's name (case-insensitively, so archives
      cannot overwrite themselves on case-insensitive filesystems);
    - exceeds ``max_entry`` uncompressed bytes, or pushes the archive
      over ``max_entries`` entries / ``max_total`` uncompressed bytes;
    - looks like a zip bomb: uncompressed size at least 64 KiB with an
      uncompressed/compressed ratio above ``max_ratio`` (only checked
      when a compressed size is available).

    Any limit may be ``None`` to disable that one check; limits that
    are given must be positive integers.
    """
    _validate_limit(max_entries, "max_entries", allow_none=True)
    _validate_limit(max_total, "max_total", allow_none=True)
    _validate_limit(max_entry, "max_entry", allow_none=True)
    _validate_limit(max_ratio, "max_ratio", allow_none=True)

    total = 0
    count = 0
    seen: set[str] = set()
    for entry in infos:
        name, size, compress_size, external_attr = _zip_entry_parts(entry)
        count += 1
        if max_entries is not None and count > max_entries:
            raise ValueError(
                f"ZIP archive has too many entries: more than "
                f"{max_entries} entries"
            )
        if not isinstance(name, str) or not name:
            raise ValueError(f"ZIP entry has an empty or invalid name: {name!r}")
        if any(ord(char) < 0x20 or ord(char) == 0x7F for char in name):
            raise ValueError(f"ZIP entry name contains control characters: {name!r}")
        if "\\" in name:
            raise ValueError(
                f"ZIP entry name contains a backslash separator: {name!r}"
            )
        if name.startswith("/") or _DRIVE_PREFIX.match(name):
            raise ValueError(f"ZIP entry has an absolute path: {name!r}")
        components = [part for part in name.split("/") if part not in ("", ".")]
        if not components:
            raise ValueError(f"ZIP entry has an empty path: {name!r}")
        if ".." in components:
            raise ValueError(f"ZIP entry path traverses upwards: {name!r}")
        # Unix symlink: file-type bits in the high half of external_attr.
        if (external_attr >> 16) & 0o170000 == 0o120000:
            raise ValueError(f"ZIP entry is a symbolic link: {name!r}")
        normalized = "/".join(components).lower()
        if normalized in seen:
            raise ValueError(f"ZIP archive contains a duplicate entry: {name!r}")
        seen.add(normalized)

        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise ValueError(
                f"ZIP entry {name!r} has an invalid size: {size!r}"
            )
        if max_entry is not None and size > max_entry:
            raise ValueError(
                f"ZIP entry {name!r} is too large: {size} bytes exceeds "
                f"the per-entry limit of {max_entry} bytes"
            )
        total += size
        if max_total is not None and total > max_total:
            raise ValueError(
                f"ZIP archive is too large uncompressed: more than "
                f"{max_total} bytes in total"
            )
        if max_ratio is not None and compress_size is not None \
                and size >= _ZIP_RATIO_MIN_ENTRY_BYTES:
            if isinstance(compress_size, bool) \
                    or not isinstance(compress_size, int) or compress_size < 0:
                raise ValueError(
                    f"ZIP entry {name!r} has an invalid compressed "
                    f"size: {compress_size!r}"
                )
            if compress_size == 0 or size / compress_size > max_ratio:
                raise ValueError(
                    f"ZIP entry {name!r} has a suspicious compression "
                    f"ratio ({size} bytes from {compress_size} compressed "
                    f"bytes; limit is {max_ratio}:1)"
                )
    return total


# ---------------------------------------------------------------------------
# Log redaction
# ---------------------------------------------------------------------------

# https://user:password@host -> https://user:[REDACTED]@host
_URL_USERINFO = re.compile(r"(https?://[^/\s:@]+:)([^/\s@]+)(@)", re.IGNORECASE)
_URL = re.compile(r"https?://[^\s<>'\")\]]+", re.IGNORECASE)
# Guardian report links are bearer tokens in the path: mask the token
# segment whatever its exact signed format (it may contain ':' or '.').
_GUARDIAN_PATH = re.compile(
    r"(?i)(?<![\w-])(/?guardian/)[A-Za-z0-9_~.:-]{16,}"
)
_LONG_URL_SEGMENT = re.compile(r"[A-Za-z0-9_-]{32,}")
_AUTHORIZATION_SCHEME = re.compile(
    r"(?i)\b(Authorization\s*:\s*)(Bearer|Basic)\s+\S+"
)
_HEADER_SECRET = re.compile(r"(?i)\b(X-Api-Key|X-Auth-Token)(\s*:\s*)\S+")
_BEARER = re.compile(r"(?i)\b(Bearer)\s+([A-Za-z0-9][A-Za-z0-9._~+/=-]{7,})")
# password=..., "api_key": "...", token: ... (value stops at , ; & or
# whitespace; a value already replaced by [REDACTED] does not re-match,
# so redaction is idempotent).
_ASSIGNMENT = re.compile(
    r"(?i)(?P<quote>[\"']?)(?P<key>password|passwd|pwd|client_secret|secret|"
    r"api[_-]?key|access[_-]?token|refresh[_-]?token|auth[_-]?token|"
    r"private[_-]?key|signature|token)(?P=quote)"
    r"(?P<sep>\s*[:=]\s*)"
    r"(?P<value>\"[^\"]*\"|'[^']*'|[^\s,;&\[\]]+)"
)
_KNOWN_TOKEN_PATTERNS = (
    # OpenAI-style keys, including sk-proj-...
    (re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{8,}"), "sk-" + REDACTED),
    # EduAssess API keys (eak_...) and guardian tokens (gdl_...).
    (re.compile(r"\b(eak|gdl)_[A-Za-z0-9_-]{8,}"), None),  # keep prefix
    # GitHub tokens.
    (re.compile(r"\b(gh[pousr])_[A-Za-z0-9]{20,}"), None),
    # AWS access key IDs.
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "AKIA" + REDACTED),
    # JWTs (three base64url segments, header starts with eyJ).
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
                r"\.[A-Za-z0-9_-]{10,}"), REDACTED),
)


def _redact_url(match: re.Match) -> str:
    """Mask token-like long path segments inside one URL.

    A segment counts as token-like only at 32+ characters of
    ``[A-Za-z0-9_-]`` containing both a letter and a digit, so ordinary
    long slugs (``/reports/first-term-broadsheet-summary/``) survive.
    Query strings are left for the assignment redactor, which knows
    which parameter names are secret.
    """
    url = match.group(0)
    scheme, _, rest = url.partition("://")
    authority, slash, path_and_query = rest.partition("/")
    if not slash:
        return url
    path, query_sep, query = path_and_query.partition("?")

    def mask_segment(segment: str) -> str:
        if _LONG_URL_SEGMENT.fullmatch(segment) \
                and any(char.isdigit() for char in segment) \
                and any(char.isalpha() for char in segment):
            return REDACTED
        return segment

    path = "/".join(mask_segment(segment) for segment in path.split("/"))
    return f"{scheme}://{authority}/{path}{query_sep}{query}"


def _redact_assignment(match: re.Match) -> str:
    value = match.group("value")
    prefix = (f"{match.group('quote')}{match.group('key')}"
              f"{match.group('quote')}{match.group('sep')}")
    if len(value) >= 2 and value[0] in "\"'" and value[-1] == value[0]:
        return f"{prefix}{value[0]}{REDACTED}{value[0]}"
    # Keep sentence punctuation that followed an unquoted value.
    trailing = ""
    while value and value[-1] in ".)":
        trailing = value[-1] + trailing
        value = value[:-1]
    return f"{prefix}{REDACTED}{trailing}"


def _redact_bearer(match: re.Match) -> str:
    token = match.group(2)
    # "Bearer certificates were presented" is prose, not a credential:
    # only mask tokens that look like one (digit/punctuation, or long).
    if len(token) >= 32 or any(
            char.isdigit() or char in "._~+/=-" for char in token):
        return f"{match.group(1)} {REDACTED}"
    return match.group(0)


def redact_text(text):
    """Mask credentials and bearer tokens in ``text`` for safe logging.

    Masks: ``sk-...`` / ``eak_...`` / ``gdl_...`` / GitHub / AWS keys
    and JWTs; ``Authorization: Bearer/Basic ...`` and
    ``X-Api-Key:``/``X-Auth-Token:`` header values; generic
    ``Bearer <token>`` values that look like tokens;
    ``password=``/``secret=``/``token=``/``api_key=`` style assignments
    (including JSON ``"password": "..."`` and URL query parameters);
    passwords in URL userinfo; and guardian-link token path segments
    plus other token-like long URL path segments.

    Ordinary prose is left alone: no separator means no assignment
    (``"the token count is 5"``), a plain word after "Bearer" is kept,
    and a long hex string outside a URL (a commit hash) is untouched.
    Redaction is idempotent. Non-string input is returned unchanged.
    This is a safety net for logs, not a substitute for not logging
    secrets in the first place.
    """
    if not isinstance(text, str):
        return text
    redacted = _URL_USERINFO.sub(r"\1" + REDACTED + r"\3", text)
    redacted = _GUARDIAN_PATH.sub(r"\1" + REDACTED, redacted)
    redacted = _URL.sub(_redact_url, redacted)
    redacted = _AUTHORIZATION_SCHEME.sub(
        lambda m: f"{m.group(1)}{m.group(2)} {REDACTED}", redacted)
    redacted = _HEADER_SECRET.sub(
        lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", redacted)
    redacted = _ASSIGNMENT.sub(_redact_assignment, redacted)
    redacted = _BEARER.sub(_redact_bearer, redacted)
    for pattern, replacement in _KNOWN_TOKEN_PATTERNS:
        if replacement is None:
            redacted = pattern.sub(
                lambda m: f"{m.group(1)}_" + REDACTED, redacted)
        else:
            redacted = pattern.sub(replacement, redacted)
    return redacted


class RedactingFilter(logging.Filter):
    """A :class:`logging.Filter` that redacts secrets from log records.

    Attach it to a handler (or logger) and every record passing through
    has :func:`redact_text` applied to its message, its ``%``-style
    arguments (tuple or dict) and any cached exception text. The record
    is mutated in place, so other handlers sharing it also see the
    redacted form -- that is intentional. Always returns ``True``: it
    redacts, it never drops records.
    """

    @staticmethod
    def _redact_arg(value):
        if not isinstance(value, str):
            return value
        redacted = redact_text(value)
        # A standalone token passed as an argument ("issued %s", token)
        # has no key/header context for redact_text to recognise; a
        # long letter+digit token-shaped string is masked whole.
        if _LONG_URL_SEGMENT.fullmatch(redacted) \
                and any(char.isdigit() for char in redacted) \
                and any(char.isalpha() for char in redacted):
            return REDACTED
        return redacted

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_text(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(self._redact_arg(arg) for arg in record.args)
        elif isinstance(record.args, dict):
            record.args = {
                key: self._redact_arg(value)
                for key, value in record.args.items()
            }
        # Secrets can also be split across the message/argument
        # boundary ("guardian/%s" + token): check the formatted
        # message too and, if it still contains something redactable,
        # replace the record with its redacted formatted form.
        try:
            formatted = record.getMessage()
        except Exception:  # malformed %-format: per-part redaction stands
            formatted = None
        if isinstance(formatted, str):
            redacted = redact_text(formatted)
            if redacted != formatted:
                record.msg = redacted
                record.args = ()
        exc_text = getattr(record, "exc_text", None)
        if isinstance(exc_text, str):
            record.exc_text = redact_text(exc_text)
        return True


# ---------------------------------------------------------------------------
# Fixed-window rate limiting
# ---------------------------------------------------------------------------


class RateLimitResult(NamedTuple):
    """Outcome of one :meth:`FixedWindowRateLimiter.check` call.

    Unpacks as ``(allowed, retry_after_seconds, remaining)``.
    """

    allowed: bool
    retry_after_seconds: float
    remaining: int


class FixedWindowRateLimiter:
    """In-memory fixed-window rate limiter with an injectable clock.

    ``clock`` is a zero-argument callable returning seconds as a float
    (default :func:`time.monotonic`) or a :class:`datetime`. Windows
    are aligned to multiples of the window length, so a key's allowance
    resets at predictable boundaries (``limit`` requests per aligned
    ``window`` seconds -- note a burst straddling a boundary can pass
    up to ``2 * limit`` requests in quick succession; that is the
    classic fixed-window trade-off, accepted here for simplicity).

    State is per-process memory guarded by a lock: suitable for one
    worker process or as a cheap first line of defence. Multi-process
    deployments that need a shared limit should also rate-limit at
    their proxy / use a shared cache; this class does not pretend to
    coordinate across processes. Use one ``(limit, window)`` pair per
    key -- checking the same key with a different window resets its
    bucket. Call :meth:`prune` periodically (or rely on buckets being
    overwritten on next use) to bound memory for one-off keys.
    """

    def __init__(self, clock=None):
        self._clock = clock if clock is not None else time.monotonic
        if not callable(self._clock):
            raise ValueError(f"clock must be callable, got {clock!r}")
        self._lock = threading.Lock()
        # key -> (window_start, window_seconds, count)
        self._buckets: dict[Hashable, tuple[float, float, int]] = {}

    def _now(self) -> float:
        now = self._clock()
        if isinstance(now, datetime):
            now = now.timestamp()
        if isinstance(now, bool) or not isinstance(now, (int, float)) \
                or not math.isfinite(now):
            raise ValueError(f"clock returned an invalid time: {now!r}")
        return float(now)

    @staticmethod
    def _validate(key, limit, window) -> float:
        if not isinstance(key, Hashable) or (isinstance(key, str)
                                             and not key.strip()):
            raise ValueError(f"rate-limit key must be a non-empty "
                             f"hashable, got {key!r}")
        _validate_limit(limit, "limit")
        if isinstance(window, bool) \
                or not isinstance(window, (int, float)) \
                or not math.isfinite(window) or window <= 0:
            raise ValueError(
                f"window must be a positive number of seconds, got {window!r}"
            )
        return float(window)

    def _bucket(self, key, window: float, now: float):
        """Current ``(window_start, count)`` for ``key`` (lock held)."""
        window_start = math.floor(now / window) * window
        stored = self._buckets.get(key)
        if stored is None or stored[0] != window_start \
                or stored[1] != window:
            return window_start, 0
        return window_start, stored[2]

    def check(self, key, limit: int, window: float) -> RateLimitResult:
        """Record one attempt for ``key`` and report whether it is allowed.

        Returns ``(allowed, retry_after_seconds, remaining)``: when
        allowed, ``retry_after_seconds`` is ``0.0`` and ``remaining``
        is the allowance left in this window after this attempt; when
        denied, ``remaining`` is ``0``, ``retry_after_seconds`` is the
        time until the next window opens, and the denied attempt does
        not consume allowance.
        """
        window = self._validate(key, limit, window)
        now = self._now()
        with self._lock:
            window_start, count = self._bucket(key, window, now)
            if count >= limit:
                self._buckets[key] = (window_start, window, count)
                return RateLimitResult(
                    False, window_start + window - now, 0)
            count += 1
            self._buckets[key] = (window_start, window, count)
            return RateLimitResult(True, 0.0, limit - count)

    def peek(self, key, limit: int, window: float) -> RateLimitResult:
        """Like :meth:`check` but without consuming allowance."""
        window = self._validate(key, limit, window)
        now = self._now()
        with self._lock:
            window_start, count = self._bucket(key, window, now)
            if count >= limit:
                return RateLimitResult(
                    False, window_start + window - now, 0)
            return RateLimitResult(True, 0.0, limit - count)

    def reset(self, key) -> None:
        """Forget ``key``'s bucket (e.g. after a successful sign-in)."""
        with self._lock:
            self._buckets.pop(key, None)

    def prune(self) -> int:
        """Drop buckets whose window has fully passed; return the count."""
        now = self._now()
        with self._lock:
            expired = [
                key for key, (start, window, _count)
                in self._buckets.items()
                if start + window <= now
            ]
            for key in expired:
                del self._buckets[key]
            return len(expired)

    def __len__(self) -> int:
        with self._lock:
            return len(self._buckets)


#: Short alias for :class:`FixedWindowRateLimiter`.
RateLimiter = FixedWindowRateLimiter


# ---------------------------------------------------------------------------
# Retention
# ---------------------------------------------------------------------------

#: Sanity cap so a milliseconds-instead-of-days mistake fails loudly.
MAX_RETENTION_DAYS = 36_500


def retention_cutoff(days: int, now: datetime | None = None) -> datetime:
    """Return the instant before which records are past retention.

    ``days`` is how long records are kept: the cutoff is
    ``now - timedelta(days=days)``, and a purge job deletes records
    strictly older than it. ``days=0`` means "keep nothing" (cutoff is
    ``now`` itself). ``now`` defaults to the current UTC time and, when
    given, must be a timezone-aware :class:`datetime` -- a naive value
    is rejected rather than guessed at, because guessing a timezone
    around a deletion boundary deletes the wrong records.
    """
    if isinstance(days, bool) or not isinstance(days, int):
        raise ValueError(f"days must be an integer, got {days!r}")
    if days < 0 or days > MAX_RETENTION_DAYS:
        raise ValueError(
            f"days must be between 0 and {MAX_RETENTION_DAYS}, got {days}"
        )
    if now is None:
        now = datetime.now(timezone.utc)
    if not isinstance(now, datetime):
        raise ValueError(f"now must be a datetime, got {now!r}")
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    return now - timedelta(days=days)
