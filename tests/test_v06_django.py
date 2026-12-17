"""v0.6 Django layer: guardian links, API keys, outbox, dashboard.

Runs without Django installed (like earlier Django tests):
source-level assertions for models/migration/admin/services/command,
plus direct tests of the pure helpers (scope rules, channel-config
default, grade distribution, core token bridge).
"""
import pathlib
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
DJANGO = ROOT / "eduassess_django"


def read(*parts):
    return DJANGO.joinpath(*parts).read_text(encoding="utf-8")


class ModelAndMigrationTests(unittest.TestCase):
    def test_guardian_link_model(self):
        source = read("models.py")
        self.assertIn("class GuardianAccessLink(models.Model):", source)
        self.assertIn('related_name="guardian_links"', source)
        self.assertIn("token_hash = models.CharField(max_length=64, unique=True)",
                      source)
        self.assertIn('related_name="eduassess_guardian_links"', source)
        for field in ("expires_at", "revoked_at", "last_accessed_at",
                      "access_count", "label"):
            self.assertIn(field, source)
        self.assertIn("def is_active(self, now=None):", source)
        # Only the hash is stored; there is no raw-token column.
        self.assertNotIn("raw_token = models.", source)

    def test_api_key_model(self):
        source = read("models.py")
        self.assertIn("class ApiKey(models.Model):", source)
        self.assertIn("prefix = models.CharField(max_length=16)", source)
        self.assertIn("key_hash = models.CharField(max_length=64, unique=True)",
                      source)
        self.assertIn('READ = "read"', source)
        self.assertIn('GENERATE = "generate"', source)
        self.assertIn("default=Scope.READ", source)
        self.assertIn("last_used_at", source)
        self.assertNotIn("raw_key = models.", source)

    def test_notification_outbox_model(self):
        source = read("models.py")
        self.assertIn("class NotificationOutbox(models.Model):", source)
        self.assertIn('related_name="notification_outbox"', source)
        for value in ('"email"', '"sms"', '"whatsapp"', '"pending"',
                      '"not_configured"', '"sent"', '"failed"'):
            self.assertIn(value, source)
        self.assertIn("default=Status.NOT_CONFIGURED", source)
        self.assertIn("never sends", source)

    def test_migration_0005(self):
        source = read("migrations", "0005_guardian_api_outbox.py")
        self.assertIn('"0004_ai_provenance"', source)
        self.assertIn("swappable_dependency(settings.AUTH_USER_MODEL)", source)
        for name in ("GuardianAccessLink", "ApiKey", "NotificationOutbox"):
            self.assertIn(f'name="{name}"', source)
        for field in ("token_hash", "key_hash", "prefix", "scope",
                      "channel", "recipient", "subject", "body",
                      "status", "detail", "access_count"):
            self.assertIn(f'"{field}"', source)

    def test_admin_registers_new_models_readonly_hashes(self):
        source = read("admin.py")
        for name in ("GuardianAccessLink", "ApiKey", "NotificationOutbox"):
            self.assertIn(f"@admin.register({name})", source)
        self.assertIn('"token_hash"', source)
        self.assertIn('"key_hash"', source)
        self.assertIn("readonly_fields", source)
        # Raw secrets are shown once via services, never created in admin.
        self.assertGreaterEqual(source.count("def has_add_permission"), 4)


class ServiceSourceTests(unittest.TestCase):
    def test_service_functions_exist(self):
        source = read("services.py")
        for name in ("issue_guardian_link", "resolve_guardian_link",
                     "revoke_guardian_link", "create_api_key",
                     "authenticate_api_key", "revoke_api_key",
                     "api_key_allows", "notification_channel_configured",
                     "queue_report_notification", "pending_notifications",
                     "dashboard_data"):
            self.assertIn(f"def {name}(", source)

    def test_core_access_helpers_used(self):
        source = read("services.py")
        self.assertIn("from eduassess.access import generate_token", source)
        self.assertIn("from eduassess.access import hash_token", source)
        self.assertIn("from eduassess.access import token_expiry", source)
        self.assertIn("from eduassess.access import is_token_valid", source)
        self.assertIn(
            "from eduassess.access import render_notification_template",
            source)

    def test_signing_and_secret_handling(self):
        source = read("services.py")
        self.assertIn('GUARDIAN_SIGNING_SALT = "eduassess-guardian"', source)
        self.assertIn("signing.Signer(salt=GUARDIAN_SIGNING_SALT)", source)
        self.assertIn("signing.BadSignature", source)
        self.assertIn('GUARDIAN_TOKEN_PREFIX = "gdl_"', source)
        self.assertIn('API_KEY_PREFIX = "eak_"', source)
        # Hashes are what get stored; raw secrets never reach audit detail.
        self.assertIn("token_hash=_hash_token(raw_token)", source)
        self.assertIn("key_hash=_hash_token(raw_key)", source)
        self.assertIn("prefix=raw_key[:12]", source)
        self.assertNotIn("detail=raw", source)
        self.assertNotIn("{raw_token}", source)
        self.assertNotIn("{raw_key}", source)

    def test_audit_actions(self):
        source = read("services.py")
        for action in ("guardian_link_issued", "guardian_link_accessed",
                       "guardian_link_revoked", "api_key_created",
                       "api_key_revoked", "notification_queued"):
            self.assertIn(f'"{action}"', source)

    def test_queue_never_sends_and_is_honest(self):
        source = read("services.py")
        self.assertIn("EDUASSESS_NOTIFICATION_", source)
        self.assertIn("EDUASSESS_SCHOOL_NAME", source)
        self.assertIn("nothing was sent", source)
        for sender in ("send_mail", "smtplib", "requests.post",
                       "urllib.request"):
            self.assertNotIn(sender, source)

    def test_dashboard_keys(self):
        source = read("services.py")
        for key in ("class_count", "student_count", "pending_approvals",
                    "approved_comments", "ai_usage", "recent_audit",
                    "subject_analytics", "grade_distribution", "summary"):
            self.assertIn(f'"{key}":', source)
        self.assertIn("ai_usage_summary()", source)
        self.assertIn("get_subject_analytics(results)", source)

    def test_management_command(self):
        source = read("management", "commands",
                      "list_notification_outbox.py")
        self.assertIn("class Command(BaseCommand):", source)
        self.assertIn('"--limit"', source)
        self.assertIn("pending_notifications(limit=limit)", source)
        self.assertIn("does not send notifications itself", source)
        self.assertTrue((DJANGO / "management" / "__init__.py").exists())
        self.assertTrue(
            (DJANGO / "management" / "commands" / "__init__.py").exists())


class PureHelperTests(unittest.TestCase):
    def test_api_key_allows_scope_rules(self):
        from eduassess_django import services
        read_key = types.SimpleNamespace(scope="read", revoked_at=None)
        gen_key = types.SimpleNamespace(scope="generate", revoked_at=None)
        revoked = types.SimpleNamespace(scope="generate",
                                        revoked_at="2026-12-17")
        self.assertTrue(services.api_key_allows(read_key, "read"))
        self.assertFalse(services.api_key_allows(read_key, "generate"))
        self.assertTrue(services.api_key_allows(gen_key, "read"))
        self.assertTrue(services.api_key_allows(gen_key, "generate"))
        self.assertFalse(services.api_key_allows(revoked, "read"))
        self.assertFalse(services.api_key_allows(None, "read"))
        self.assertFalse(services.api_key_allows(gen_key, "admin"))
        self.assertTrue(services.api_key_allows(
            {"scope": "generate", "revoked_at": None}, "read"))

    def test_notification_channel_configured_defaults_false(self):
        from eduassess_django import services
        for channel in ("email", "sms", "whatsapp"):
            self.assertFalse(services.notification_channel_configured(channel))
        with self.assertRaises(ValueError):
            services.notification_channel_configured("pigeon")

    def test_grade_distribution_pure(self):
        from eduassess_django import services
        subject = lambda grade: types.SimpleNamespace(grade=grade)
        results = [
            types.SimpleNamespace(subjects=[subject("A"), subject("B")]),
            types.SimpleNamespace(subjects=[subject("A"), subject("F")]),
            types.SimpleNamespace(subjects=[]),
        ]
        self.assertEqual(services._grade_distribution(results),
                         {"A": 2, "B": 1, "F": 1})
        self.assertEqual(services._grade_distribution([]), {})

    def test_core_token_bridge(self):
        from eduassess_django import services
        raw = services._generate_token("gdl_")
        self.assertTrue(raw.startswith("gdl_"))
        digest = services._hash_token(raw)
        self.assertEqual(len(digest), 64)
        self.assertNotEqual(digest, raw)
        key = services._generate_token("eak_")
        self.assertTrue(key.startswith("eak_"))
        self.assertEqual(len(key[:12]), 12)

    def test_render_notification_blank_session(self):
        from eduassess_django import services
        subject, body = services._render_notification(
            channel="email", student_name="Synthetic Student",
            term="Term 1", session="", school_name="Example School",
            report_url="https://example.invalid/report")
        self.assertIn("Synthetic Student", subject)
        self.assertIn("current session", subject)
        self.assertIn("https://example.invalid/report", body)
        subject, body = services._render_notification(
            channel="sms", student_name="Synthetic Student",
            term="Term 1", session="2026/2027",
            school_name="Example School", report_url="")
        self.assertEqual(subject, "")
        self.assertIn("2026/2027", body)


if __name__ == "__main__":
    unittest.main()
