"""v0.9 Django layer: security headers, rate limiting, upload limits,
retention purge, error templates, production hardening.

Runs without Django installed (like earlier Django tests): direct
tests of the pure logic in ``eduassess_django.middleware`` /
``ratelimit`` (neither imports Django at top level) with fake
cache/request/response objects, plus source-level assertions for the
view wiring, management command, templates and demo settings. Live
Django behaviour (middleware in the stack, 429s through the test
client, purge against a database) is verified by the Django smoke
run, not here.
"""
import pathlib
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
DJANGO = ROOT / "eduassess_django"


def read(*parts):
    return DJANGO.joinpath(*parts).read_text(encoding="utf-8")


def read_root(*parts):
    return ROOT.joinpath(*parts).read_text(encoding="utf-8")


class FakeCache:
    """Minimal Django-cache stand-in (incr raises ValueError if absent,
    like Django's backends)."""

    def __init__(self):
        self.store = {}
        self.timeouts = {}

    def get(self, key):
        return self.store.get(key)

    def set(self, key, value, timeout=None):
        self.store[key] = value

    def add(self, key, value, timeout=None):
        if key in self.store:
            return False
        self.store[key] = value
        self.timeouts[key] = timeout
        return True

    def incr(self, key):
        if key not in self.store:
            raise ValueError("key does not exist")
        self.store[key] += 1
        return self.store[key]


class BrokenCache:
    def get(self, key):
        raise ConnectionError("cache down")

    def add(self, key, value, timeout=None):
        raise ConnectionError("cache down")

    def incr(self, key):
        raise ConnectionError("cache down")


def fake_request(ip="203.0.113.7", forwarded=None):
    meta = {"REMOTE_ADDR": ip}
    if forwarded is not None:
        meta["HTTP_X_FORWARDED_FOR"] = forwarded
    return types.SimpleNamespace(META=meta)


class SecurityHeaderTests(unittest.TestCase):
    def setUp(self):
        from eduassess_django import middleware

        self.middleware = middleware

    def test_default_headers(self):
        headers = self.middleware.security_headers({})
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(headers["Referrer-Policy"], "same-origin")
        self.assertEqual(headers["X-Frame-Options"], "DENY")
        self.assertEqual(
            headers["Cross-Origin-Opener-Policy"], "same-origin")
        for feature in ("camera=()", "microphone=()", "geolocation=()",
                        "payment=()"):
            self.assertIn(feature, headers["Permissions-Policy"])

    def test_default_csp_directives(self):
        csp = self.middleware.security_headers({})[
            "Content-Security-Policy"]
        directives = {}
        for part in csp.split(";"):
            name, _, value = part.strip().partition(" ")
            directives[name] = value
        self.assertEqual(directives["default-src"], "'self'")
        # No inline script anywhere: script-src stays strict.
        self.assertEqual(directives["script-src"], "'self'")
        # Inline <style>/style= in templates: documented weakening.
        self.assertEqual(directives["style-src"], "'self' 'unsafe-inline'")
        self.assertEqual(directives["img-src"], "'self' data: https:")
        self.assertEqual(directives["font-src"], "'self'")
        self.assertEqual(directives["connect-src"], "'self'")
        self.assertEqual(directives["frame-ancestors"], "'none'")
        self.assertEqual(directives["base-uri"], "'self'")
        self.assertEqual(directives["form-action"], "'self'")

    def test_no_inline_script_in_templates(self):
        # The strict script-src above depends on this staying true.
        for template in (DJANGO / "templates").rglob("*.html"):
            self.assertNotIn(
                "<script", template.read_text(encoding="utf-8").lower(),
                str(template),
            )

    def test_csp_configurable_and_disableable(self):
        custom = self.middleware.security_headers(
            {"EDUASSESS_CSP": "default-src 'none'"})
        self.assertEqual(custom["Content-Security-Policy"],
                         "default-src 'none'")
        mapping = self.middleware.security_headers({"EDUASSESS_CSP": {
            "default-src": "'self'",
            "img-src": ["'self'", "https:"],
        }})
        self.assertEqual(
            mapping["Content-Security-Policy"],
            "default-src 'self'; img-src 'self' https:",
        )
        for disabled in ("", False, None):
            headers = self.middleware.security_headers(
                {"EDUASSESS_CSP": disabled})
            self.assertNotIn("Content-Security-Policy", headers)
            self.assertIn("X-Content-Type-Options", headers)

    def test_headers_disableable_wholesale(self):
        self.assertEqual(self.middleware.security_headers(
            {"EDUASSESS_SECURITY_HEADERS_ENABLED": False}), {})

    def test_apply_never_overwrites_view_headers(self):
        # Guardian pages set no-referrer; the middleware default
        # (same-origin) must not weaken it.
        response = {"Referrer-Policy": "no-referrer",
                    "Cache-Control": "no-store"}
        self.middleware.apply_security_headers(response, {})
        self.assertEqual(response["Referrer-Policy"], "no-referrer")
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(response["X-Frame-Options"], "DENY")
        self.assertIn("Content-Security-Policy", response)

    def test_middleware_callable(self):
        seen = {}

        def get_response(request):
            seen["request"] = request
            return {}

        middleware = self.middleware.SecurityHeadersMiddleware(get_response)
        # No Django settings configured here: defaults apply.
        response = middleware(fake_request())
        self.assertIn("Content-Security-Policy", response)
        self.assertIsNotNone(seen["request"])


class RateLimitParseTests(unittest.TestCase):
    def setUp(self):
        from eduassess_django import ratelimit

        self.ratelimit = ratelimit

    def test_parse_forms(self):
        parse = self.ratelimit.parse_rate_limit
        self.assertEqual(parse("30/60", (1, 2)), (30, 60))
        self.assertEqual(parse("30/60s", (1, 2)), (30, 60))
        self.assertEqual(parse(" 10 / 30 ", (1, 2)), (10, 30))
        self.assertEqual(parse((5, 15), (1, 2)), (5, 15))
        self.assertEqual(parse([5, 15], (1, 2)), (5, 15))
        self.assertEqual(parse(7, (1, 45)), (7, 45))
        self.assertEqual(parse("7", (1, 45)), (7, 45))

    def test_parse_fallbacks_and_disabled(self):
        parse = self.ratelimit.parse_rate_limit
        for bad in (None, "", "abc", "10/0", "10/-5", (1,), (1, 2, 3),
                    True, {"limit": 1}):
            self.assertEqual(parse(bad, (30, 60)), (30, 60), repr(bad))
        # Explicit zero disables the bucket; it is not a typo fallback.
        self.assertEqual(parse("0/60", (30, 60)), (0, 60))
        self.assertEqual(parse(0, (30, 60)), (0, 60))

    def test_named_defaults_and_overrides(self):
        rl = self.ratelimit
        self.assertEqual(
            rl.rate_limit_for("EDUASSESS_RATE_LIMIT_GUARDIAN", {}), (30, 60))
        self.assertEqual(
            rl.rate_limit_for(
                "EDUASSESS_RATE_LIMIT_API_AUTH_FAILURES", {}), (10, 60))
        self.assertEqual(
            rl.rate_limit_for("EDUASSESS_RATE_LIMIT_GENERATE", {}), (20, 60))
        self.assertEqual(
            rl.rate_limit_for("EDUASSESS_RATE_LIMIT_GUARDIAN",
                              {"EDUASSESS_RATE_LIMIT_GUARDIAN": "5/10"}),
            (5, 10),
        )


class RateLimitBehaviourTests(unittest.TestCase):
    def setUp(self):
        from eduassess_django import ratelimit

        self.ratelimit = ratelimit
        self.cache = FakeCache()

    def test_fixed_window_counts_then_blocks(self):
        rl = self.ratelimit
        request = fake_request()
        results = [
            rl.check_rate_limit(request, "guardian", 3, 60,
                                cache=self.cache)
            for _ in range(4)
        ]
        self.assertEqual([r.count for r in results], [1, 2, 3, 4])
        self.assertEqual([r.allowed for r in results],
                         [True, True, True, False])
        self.assertFalse(results[-1])  # truthiness mirrors allowed
        self.assertEqual(results[-1].retry_after, 60)
        # Window is the cache timeout of the first hit.
        self.assertEqual(list(self.cache.timeouts.values()), [60])

    def test_buckets_and_clients_are_separate(self):
        rl = self.ratelimit
        rl.check_rate_limit(fake_request(), "guardian", 1, 60,
                            cache=self.cache)
        other_bucket = rl.check_rate_limit(
            fake_request(), "generate", 1, 60, cache=self.cache)
        other_client = rl.check_rate_limit(
            fake_request(ip="198.51.100.9"), "guardian", 1, 60,
            cache=self.cache)
        self.assertTrue(other_bucket.allowed)
        self.assertTrue(other_client.allowed)

    def test_peek_does_not_record(self):
        rl = self.ratelimit
        request = fake_request()
        for _ in range(3):
            peek = rl.peek_rate_limit(request, "api_auth_failures", 2, 60,
                                      cache=self.cache)
            self.assertTrue(peek.allowed)
            self.assertEqual(peek.count, 0)
        rl.check_rate_limit(request, "api_auth_failures", 2, 60,
                            cache=self.cache)
        rl.check_rate_limit(request, "api_auth_failures", 2, 60,
                            cache=self.cache)
        peek = rl.peek_rate_limit(request, "api_auth_failures", 2, 60,
                                  cache=self.cache)
        self.assertEqual(peek.count, 2)
        self.assertFalse(peek.allowed)  # budget spent

    def test_disabled_bucket_always_allows(self):
        result = self.ratelimit.check_rate_limit(
            fake_request(), "guardian", 0, 60, cache=self.cache)
        self.assertTrue(result.allowed)
        self.assertEqual(self.cache.store, {})

    def test_cache_failure_fails_open(self):
        rl = self.ratelimit
        with self.assertLogs("eduassess_django.ratelimit", "WARNING"):
            result = rl.check_rate_limit(
                fake_request(), "guardian", 1, 60, cache=BrokenCache())
        self.assertTrue(result.allowed)
        with self.assertLogs("eduassess_django.ratelimit", "WARNING"):
            peek = rl.peek_rate_limit(
                fake_request(), "guardian", 1, 60, cache=BrokenCache())
        self.assertTrue(peek.allowed)

    def test_client_ip_ignores_spoofed_forwarded_for(self):
        rl = self.ratelimit
        request = fake_request(ip="203.0.113.7",
                               forwarded="198.51.100.1, 10.0.0.1")
        # Untrusted by default: X-Forwarded-For must not move buckets.
        self.assertEqual(rl.client_ip(request, settings_obj={}),
                         "203.0.113.7")
        self.assertEqual(
            rl.client_ip(request,
                         settings_obj={"EDUASSESS_TRUST_PROXY": True}),
            "198.51.100.1",
        )
        self.assertEqual(rl.client_ip(types.SimpleNamespace(META={}),
                                      settings_obj={}), "unknown")

    def test_cache_key_hashes_ip(self):
        key = self.ratelimit.cache_key("guardian", "203.0.113.7")
        self.assertNotIn("203.0.113.7", key)
        self.assertTrue(key.startswith("eduassess:rl:guardian:"))


class ViewWiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.views = read("views.py")

    def test_guardian_limited_before_token_resolution(self):
        for view in ("def guardian_report(request, token):",
                     "def guardian_report_pdf(request, token):"):
            start = self.views.index(view)
            chunk = self.views[start:start + 400]
            self.assertIn("_guardian_rate_limit(request)", chunk, view)
            self.assertLess(chunk.index("_guardian_rate_limit(request)"),
                            chunk.index("_guardian_report(token)"), view)
        self.assertIn('"EDUASSESS_RATE_LIMIT_GUARDIAN", "guardian"',
                      self.views)
        # 429 keeps the guardian privacy headers.
        self.assertIn("_guardian_headers(_rate_limited_text(result))",
                      self.views)

    def test_api_auth_failures_counted_only(self):
        self.assertIn("peek_setting_rate_limit(", self.views)
        self.assertIn('"EDUASSESS_RATE_LIMIT_API_AUTH_FAILURES"', self.views)
        self.assertIn('"api_auth_failures"', self.views)
        # Recording happens on the invalid-key path, after the
        # insufficient-scope (valid key) return.
        gate = self.views[self.views.index("def _api_gate("):]
        gate = gate[:gate.index("\ndef api_staff_required")]
        self.assertLess(gate.index("insufficient_scope"),
                        gate.index("check_setting_rate_limit("))
        self.assertIn("failures only", gate)

    def test_generate_limited_html_and_api(self):
        self.assertGreaterEqual(
            self.views.count('"EDUASSESS_RATE_LIMIT_GENERATE"'), 2)
        self.assertIn("_generate_bucket(request)", self.views)
        self.assertIn("Too many comment generation requests", self.views)

    def test_generic_429_bodies_with_retry_after(self):
        self.assertIn('{"error": "too many requests", '
                      '"code": "rate_limited"}', self.views)
        self.assertIn('"Too many requests. Please try again later."',
                      self.views)
        self.assertGreaterEqual(self.views.count('response["Retry-After"]'),
                                2)
        self.assertIn("status=429", self.views)

    def test_upload_limits(self):
        for marker in ("EDUASSESS_MAX_UPLOAD_BYTES",
                       "EDUASSESS_MAX_BACKUP_BYTES",
                       "DEFAULT_MAX_UPLOAD_BYTES = 5 * 1024 * 1024",
                       "DEFAULT_MAX_BACKUP_BYTES = 20 * 1024 * 1024",
                       '{".csv", ".xlsx"}', '{".json"}',
                       "Unsupported file type", "is too large",
                       "upload.size"):
            self.assertIn(marker, self.views, marker)
        # Size/extension checked before the whole file is read.
        csv_view = self.views[self.views.index("def csv_import("):]
        csv_view = csv_view[:csv_view.index("\ndef _results_url")]
        self.assertLess(csv_view.index("_upload_error("),
                        csv_view.index("raw = upload.read()"))
        backup = self.views[self.views.index("def backup_page("):]
        backup = backup[:backup.index("\ndef backup_download")]
        self.assertLess(backup.index("_upload_error("),
                        backup.index("raw = upload.read()"))


class AuditCsvEscapeTests(unittest.TestCase):
    def test_formula_cells_escaped(self):
        import csv
        import io

        from eduassess_django import services

        entry = {
            "created_at": None,
            "action": "=cmd",
            "actor_label": "+attacker",
            "student_id": "@SUM(1+1)",
            "detail": "-2+2",
        }
        rows = list(csv.reader(io.StringIO(
            services.audit_csv_text([entry]))))
        self.assertEqual(rows[0], ["created_at", "action", "actor",
                                   "student_id", "detail"])
        for cell in rows[1][1:]:
            # Neutralised (quote- or tab-prefixed), never a bare formula.
            self.assertTrue(cell.startswith(("'", "\t")), cell)
            self.assertNotIn(cell[:1], "=+-@")

    def test_normal_cells_unchanged(self):
        import csv
        import io

        from eduassess_django import services

        entry = {
            "created_at": None, "action": "csv_import",
            "actor_label": "Mrs Bello", "student_id": "STU-001",
            "detail": "Imported 3 scores",
        }
        rows = list(csv.reader(io.StringIO(
            services.audit_csv_text([entry]))))
        self.assertEqual(rows[1][1:], ["csv_import", "Mrs Bello",
                                       "STU-001", "Imported 3 scores"])


class PurgeCommandTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = read("management", "commands", "purge_expired.py")

    def test_retention_settings_and_defaults(self):
        for marker in ("EDUASSESS_RETENTION_GUARDIAN_DAYS",
                       "EDUASSESS_RETENTION_OUTBOX_DAYS",
                       "EDUASSESS_RETENTION_AUDIT_DAYS",
                       '"--guardian-days"', '"--outbox-days"',
                       '"--audit-days"', "0 = keep forever"):
            self.assertIn(marker, self.source, marker)
        self.assertIn('("guardian_days", '
                      '"EDUASSESS_RETENTION_GUARDIAN_DAYS", 30,',
                      self.source)
        self.assertIn('("outbox_days", '
                      '"EDUASSESS_RETENTION_OUTBOX_DAYS", 90,', self.source)
        self.assertIn('("audit_days", '
                      '"EDUASSESS_RETENTION_AUDIT_DAYS", 365,', self.source)

    def test_dry_run_default_apply_deletes(self):
        self.assertIn('"--apply"', self.source)
        self.assertIn('"--dry-run"', self.source)
        self.assertIn("Dry run:", self.source)
        self.assertIn("would delete", self.source)
        # Deletion is gated on apply.
        self.assertIn("if apply and count:", self.source)
        self.assertIn("queryset.delete()", self.source)
        self.assertIn("pass only one of --apply and --dry-run",
                      self.source)

    def test_querysets_use_model_fields(self):
        for marker in ("GuardianAccessLink.objects.filter(",
                       "expires_at__lt=cutoff",
                       "revoked_at__isnull=True",
                       "revoked_at__lt=cutoff",
                       "NotificationOutbox.objects.filter(",
                       "AuditLog.objects.filter(",
                       "created_at__lt=now - timedelta"):
            self.assertIn(marker, self.source, marker)


class ErrorTemplateTests(unittest.TestCase):
    def test_standalone_generic_templates(self):
        for name, heading in (("404.html", "Page not found"),
                              ("500.html", "Something went wrong")):
            text = read("templates", name)
            self.assertIn(heading, text, name)
            self.assertIn("<!DOCTYPE html>", text, name)
            # No template variables/exception detail, no inheritance.
            self.assertNotIn("{{", text, name)
            self.assertNotIn("{% extends", text, name)
            self.assertNotIn("exception", text.lower(), name)
            self.assertNotIn("traceback", text.lower(), name)


class SettingsTests(unittest.TestCase):
    def test_middleware_in_both_settings(self):
        for parts in (
            ("examples", "django_demo", "demo_project", "settings.py"),
            ("examples", "django_demo", "demo_project",
             "production_settings.py"),
        ):
            source = read_root(*parts)
            self.assertIn(
                '"eduassess_django.middleware.SecurityHeadersMiddleware"',
                source, str(parts),
            )
            # First in MIDDLEWARE (response phase last).
            self.assertLess(
                source.index("SecurityHeadersMiddleware"),
                source.index("django.middleware.security.SecurityMiddleware"),
            )

    def test_production_hardening(self):
        source = read_root("examples", "django_demo", "demo_project",
                           "production_settings.py")
        for marker in (
            'EDUASSESS_SECURE_COOKIES = _env_bool('
            '"EDUASSESS_SECURE_COOKIES", not DEBUG)',
            "SESSION_COOKIE_SECURE = EDUASSESS_SECURE_COOKIES",
            "CSRF_COOKIE_SECURE = EDUASSESS_SECURE_COOKIES",
            '"EDUASSESS_HSTS_SECONDS", 31536000 if '
            "EDUASSESS_SECURE_COOKIES else 0",
            "SECURE_HSTS_INCLUDE_SUBDOMAINS",
            'SECURE_SSL_REDIRECT = _env_bool('
            '"EDUASSESS_SECURE_SSL_REDIRECT", False)',
            'SESSION_COOKIE_AGE = _env_int('
            '"EDUASSESS_SESSION_COOKIE_AGE", 8 * 60 * 60)',
            "SESSION_EXPIRE_AT_BROWSER_CLOSE",
            "SESSION_COOKIE_SAMESITE",
            "CSRF_COOKIE_SAMESITE",
            "EDUASSESS_LOG_LEVEL",
            "LOGGING = {",
            '"eduassess_django": {',
            "eduassess.security.RedactingFilter",
            # Plain-logging fallback when the core filter is absent.
            "_LOG_HANDLER_FILTERS = []",
        ):
            self.assertIn(marker, source, marker)
        # Demo key must not leak into production settings.
        self.assertNotIn("demo-only-insecure-key", source)


if __name__ == "__main__":
    unittest.main()
