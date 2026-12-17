"""Cache-based fixed-window rate limiting for EduAssess views (v0.9).

Used for the surfaces an unauthenticated or low-trust caller can hit
repeatedly: guardian report links, API-key authentication failures,
and AI comment generation. Buckets are per client IP (hashed, so raw
IPs are not stored in cache keys) and per surface name.

Client identity: ``REMOTE_ADDR`` only. ``X-Forwarded-For`` is
spoofable by any direct client, so it is honoured only when the host
sets ``EDUASSESS_TRUST_PROXY = True`` -- i.e. the app is only
reachable through a proxy that overwrites/appends that header. With
trust enabled the *first* (left-most, original client) entry is used.

Settings (``"limit/window_seconds"`` string or ``(limit, window)``
tuple; a limit of ``0`` disables that bucket):

* ``EDUASSESS_RATE_LIMIT_GUARDIAN`` -- default ``"30/60"``
* ``EDUASSESS_RATE_LIMIT_API_AUTH_FAILURES`` -- default ``"10/60"``
* ``EDUASSESS_RATE_LIMIT_GENERATE`` -- default ``"20/60"``
* ``EDUASSESS_RATE_LIMIT_VERIFY`` -- default ``"20/60"`` (report
  verification-code checks, v1.1)
* ``EDUASSESS_RATE_LIMIT_QUIZ`` -- default ``"30/60"`` (public
  quiz-attempt code page, v1.7)
* ``EDUASSESS_RATE_LIMIT_ASSIGNMENT`` -- default ``"30/60"`` (public
  assignment submission code page, v1.8)
* ``EDUASSESS_TRUST_PROXY`` -- default ``False``

Failure mode: **fail-open**. If the cache backend errors (or Django's
cache is unavailable), the request is allowed and a warning is logged
under ``eduassess_django.ratelimit``. Rate limiting here is abuse
damping, not an authentication control -- the guardian token and API
key checks still run -- so a cache outage must not take report pages
or the API down with it. Hosts that need fail-closed behaviour should
enforce limits at their reverse proxy as well.

``Retry-After`` is the full window: Django's cache API does not expose
remaining TTL portably, so the window is an honest upper bound.

No Django is imported at top level: parsing, client-IP and key logic
are pure and unit-tested without Django; the cache and settings are
resolved lazily. A ``cache=`` argument (any object with
``add``/``incr``/``get`` like Django's backends) can be injected.
"""
import hashlib
import logging
from dataclasses import dataclass

logger = logging.getLogger("eduassess_django.ratelimit")

DEFAULT_RATE_LIMITS = {
    "EDUASSESS_RATE_LIMIT_GUARDIAN": (30, 60),
    "EDUASSESS_RATE_LIMIT_API_AUTH_FAILURES": (10, 60),
    "EDUASSESS_RATE_LIMIT_GENERATE": (20, 60),
    "EDUASSESS_RATE_LIMIT_VERIFY": (20, 60),
    "EDUASSESS_RATE_LIMIT_QUIZ": (30, 60),
    "EDUASSESS_RATE_LIMIT_ASSIGNMENT": (30, 60),
}

_MISSING = object()


@dataclass(frozen=True)
class RateLimitResult:
    """Outcome of one rate-limit check.

    ``allowed`` is False once the count in the current window exceeds
    the limit. Truthiness mirrors ``allowed`` so
    ``if not check_rate_limit(...):`` reads naturally.
    """

    allowed: bool
    count: int
    limit: int
    window: int

    @property
    def retry_after(self):
        """Seconds to advertise in ``Retry-After`` (window upper bound)."""
        return self.window

    def __bool__(self):
        return self.allowed


def parse_rate_limit(value, default):
    """Normalise a rate-limit setting to ``(limit, window_seconds)``.

    Accepts ``"30/60"`` (optionally ``"30/60s"``), a ``(30, 60)``
    tuple/list, or a bare int (limit with the default window).
    ``None``/unset and anything unparsable or with a non-positive
    window falls back to ``default`` -- a typo in settings must not
    silently disable or break limiting. A limit of ``0`` (or negative)
    is kept as ``0``: that bucket is explicitly disabled.
    """
    default_limit, default_window = default
    if value is None or value is _MISSING:
        return (int(default_limit), int(default_window))
    try:
        if isinstance(value, str):
            text = value.strip().lower().removesuffix("s").strip()
            limit_text, sep, window_text = text.partition("/")
            if not sep:
                limit, window = int(limit_text), int(default_window)
            else:
                limit = int(limit_text.strip())
                window = int(window_text.strip().removesuffix("s"))
        elif isinstance(value, (tuple, list)):
            if len(value) != 2:
                return (int(default_limit), int(default_window))
            limit, window = int(value[0]), int(value[1])
        elif isinstance(value, bool):
            return (int(default_limit), int(default_window))
        elif isinstance(value, int):
            limit, window = value, int(default_window)
        else:
            return (int(default_limit), int(default_window))
    except (TypeError, ValueError):
        return (int(default_limit), int(default_window))
    if window <= 0:
        return (int(default_limit), int(default_window))
    return (max(limit, 0), window)


def _setting(name, default=_MISSING, settings_obj=None):
    if settings_obj is not None:
        if isinstance(settings_obj, dict):
            return settings_obj.get(name, default)
        return getattr(settings_obj, name, default)
    try:
        from django.conf import settings

        return getattr(settings, name, default)
    except Exception:
        return default


def rate_limit_for(setting_name, settings_obj=None):
    """``(limit, window)`` for a named setting, with its default."""
    default = DEFAULT_RATE_LIMITS[setting_name]
    return parse_rate_limit(_setting(setting_name, _MISSING, settings_obj),
                            default)


def client_ip(request, trust_proxy=None, settings_obj=None):
    """Client IP for bucketing: ``REMOTE_ADDR``, XFF only if trusted."""
    meta = getattr(request, "META", None) or {}
    if trust_proxy is None:
        trust_proxy = bool(
            _setting("EDUASSESS_TRUST_PROXY", False, settings_obj))
    if trust_proxy:
        forwarded = (meta.get("HTTP_X_FORWARDED_FOR") or "").strip()
        if forwarded:
            first = forwarded.split(",")[0].strip()
            if first:
                return first
    return (meta.get("REMOTE_ADDR") or "unknown").strip() or "unknown"


def cache_key(bucket, ip):
    """Hashed cache key; raw IPs never appear in the cache."""
    digest = hashlib.sha256(f"{bucket}\0{ip}".encode("utf-8")).hexdigest()
    return f"eduassess:rl:{bucket}:{digest[:32]}"


def _default_cache():
    from django.core.cache import cache

    return cache


def check_rate_limit(request, bucket, limit, window, cache=None,
                     settings_obj=None):
    """Record one hit in ``bucket`` for this client; return the result.

    Fixed window: the first hit creates the counter with the window as
    its cache timeout, later hits increment it. ``limit <= 0`` means
    the bucket is disabled (always allowed, nothing recorded).
    Cache errors fail open (see module docstring).
    """
    limit, window = int(limit), int(window)
    if limit <= 0:
        return RateLimitResult(True, 0, limit, window)
    key = cache_key(bucket, client_ip(request, settings_obj=settings_obj))
    try:
        backend = cache if cache is not None else _default_cache()
        if backend.add(key, 1, timeout=window):
            count = 1
        else:
            try:
                count = backend.incr(key)
            except ValueError:
                # Counter expired between add() and incr(): start a
                # fresh window (add may still lose a race; then incr).
                if backend.add(key, 1, timeout=window):
                    count = 1
                else:
                    count = backend.incr(key)
    except Exception:
        logger.warning(
            "rate-limit cache unavailable for bucket %r; failing open",
            bucket, exc_info=True,
        )
        return RateLimitResult(True, 0, limit, window)
    return RateLimitResult(count <= limit, int(count), limit, window)


def peek_rate_limit(request, bucket, limit, window, cache=None,
                    settings_obj=None):
    """Current count for this client *without* recording a hit.

    For count-failures-only surfaces: peek before authenticating,
    record with :func:`check_rate_limit` only on failure.
    """
    limit, window = int(limit), int(window)
    if limit <= 0:
        return RateLimitResult(True, 0, limit, window)
    key = cache_key(bucket, client_ip(request, settings_obj=settings_obj))
    try:
        backend = cache if cache is not None else _default_cache()
        count = backend.get(key) or 0
    except Exception:
        logger.warning(
            "rate-limit cache unavailable for bucket %r; failing open",
            bucket, exc_info=True,
        )
        return RateLimitResult(True, 0, limit, window)
    return RateLimitResult(int(count) < limit, int(count), limit, window)


def check_setting_rate_limit(request, setting_name, bucket, cache=None,
                             settings_obj=None):
    """``check_rate_limit`` using a named ``EDUASSESS_RATE_LIMIT_*``."""
    limit, window = rate_limit_for(setting_name, settings_obj)
    return check_rate_limit(request, bucket, limit, window, cache=cache,
                            settings_obj=settings_obj)


def peek_setting_rate_limit(request, setting_name, bucket, cache=None,
                            settings_obj=None):
    """``peek_rate_limit`` using a named ``EDUASSESS_RATE_LIMIT_*``."""
    limit, window = rate_limit_for(setting_name, settings_obj)
    return peek_rate_limit(request, bucket, limit, window, cache=cache,
                           settings_obj=settings_obj)
