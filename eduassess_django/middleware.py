"""Security response headers for the EduAssess Django layer (v0.9).

Add ``"eduassess_django.middleware.SecurityHeadersMiddleware"`` to
``MIDDLEWARE`` (the demo settings do). It only *adds* headers: a header
already set by a view is never overwritten, so e.g. the guardian
report's stricter ``Referrer-Policy: no-referrer`` (the URL is the
credential) always wins over the ``same-origin`` default here.

Content-Security-Policy notes, checked against the shipped templates
and core HTML renderers (``eduassess.report``/``broadsheet``/
``transcript``/``branding``):

* No template or renderer emits an inline (or any) ``<script>``, so
  ``script-src 'self'`` needs no ``'unsafe-inline'``.
* Templates and renderers *do* use inline ``<style>`` blocks and
  ``style="..."`` attributes (branding colours), so ``style-src``
  carries ``'unsafe-inline'`` -- the one deliberate weakening. Moving
  those styles to static files would let a host drop it via
  ``EDUASSESS_CSP``.
* ``img-src`` allows ``https:`` and ``data:`` because the school logo
  is a host-configured URL (``logo_url`` branding setting) that may be
  hosted off-origin; it is referenced, never fetched server-side.

Settings (all optional):

* ``EDUASSESS_SECURITY_HEADERS_ENABLED`` (default ``True``) -- set
  ``False`` to disable this middleware entirely (e.g. when a reverse
  proxy sets equivalent headers).
* ``EDUASSESS_CSP`` -- replace the default policy: a string is used
  verbatim, a mapping of directive -> value (string or iterable) is
  joined, and ``""``/``False``/``None``-explicitly-set disables only
  the CSP header (other headers still apply). Unset = default below.

This module imports no Django at top level, so the pure header logic
is unit-testable without Django installed; settings are read lazily
per request (which also honours ``override_settings`` in tests).
"""

DEFAULT_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: https:; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)

# Header name -> value. Content-Security-Policy is resolved separately
# because EDUASSESS_CSP can replace/disable it.
DEFAULT_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
    "X-Frame-Options": "DENY",
    "Cross-Origin-Opener-Policy": "same-origin",
}

_MISSING = object()


def _setting(name, default=_MISSING, settings_obj=None):
    """Read ``name`` from ``settings_obj`` (mapping/object) or Django.

    Returns ``default`` when unset/unavailable. ``_MISSING`` as the
    default lets callers distinguish "unset" from "set to None".
    """
    if settings_obj is not None:
        if isinstance(settings_obj, dict):
            return settings_obj.get(name, default)
        return getattr(settings_obj, name, default)
    try:
        from django.conf import settings

        return getattr(settings, name, default)
    except Exception:
        # No Django installed / settings not configured.
        return default


def resolve_csp(settings_obj=None):
    """Effective CSP string, or ``None`` when CSP is disabled.

    Unset ``EDUASSESS_CSP`` -> :data:`DEFAULT_CSP`; a string is used
    verbatim; a mapping is joined as ``directive value; ...`` (values
    may be strings or iterables of sources); ``""``/``False``/``None``
    (explicitly set) disables the header.
    """
    value = _setting("EDUASSESS_CSP", _MISSING, settings_obj)
    if value is _MISSING:
        return DEFAULT_CSP
    if not value:
        return None
    if isinstance(value, dict):
        parts = []
        for directive, sources in value.items():
            if isinstance(sources, (list, tuple)):
                sources = " ".join(str(s) for s in sources)
            parts.append(f"{directive} {sources}".strip())
        return "; ".join(parts) or None
    return str(value)


def security_headers(settings_obj=None):
    """Ordered ``{header: value}`` this middleware would add.

    Empty when ``EDUASSESS_SECURITY_HEADERS_ENABLED`` is false.
    """
    if not _setting("EDUASSESS_SECURITY_HEADERS_ENABLED", True, settings_obj):
        return {}
    headers = {}
    csp = resolve_csp(settings_obj)
    if csp:
        headers["Content-Security-Policy"] = csp
    headers.update(DEFAULT_SECURITY_HEADERS)
    return headers


def _response_has(response, name):
    try:
        return name in response
    except Exception:
        headers = getattr(response, "headers", None)
        return headers is not None and name in headers


def apply_security_headers(response, settings_obj=None):
    """Add missing security headers to ``response``; return it.

    Headers already present (set by the view or an earlier middleware)
    are left exactly as they are.
    """
    for name, value in security_headers(settings_obj).items():
        if not _response_has(response, name):
            response[name] = value
    return response


class SecurityHeadersMiddleware:
    """Django middleware adding the headers above to every response."""

    def __init__(self, get_response=None):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        return self.process_response(request, response)

    def process_response(self, request, response):
        return apply_security_headers(response)
