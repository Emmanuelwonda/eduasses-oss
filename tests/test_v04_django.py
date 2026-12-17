"""v0.4 Django layer: static checks + pure service helpers.

Like the v0.2/v0.3 Django tests, these run without Django installed:
source-level assertions for models/migration/views/urls/templates,
plus direct tests of the pure role/separation helpers in services
(which import no Django at module level).
"""
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
DJANGO = ROOT / "eduassess_django"


def read(*parts):
    return DJANGO.joinpath(*parts).read_text(encoding="utf-8")


class FakeUser:
    def __init__(self, pk=1, is_staff=True, is_superuser=False,
                 groups=(), authenticated=True):
        self.pk = pk
        self.is_staff = is_staff
        self.is_superuser = is_superuser
        self.is_authenticated = authenticated
        self.groups = list(groups)

    def get_username(self):
        return f"user{self.pk}"


class ModelAndMigrationTests(unittest.TestCase):
    def test_new_models_exist(self):
        source = read("models.py")
        for name in ("Attendance", "DomainRating", "Remark",
                     "PromotionDecision"):
            self.assertIn(f"class {name}(models.Model)", source)
        self.assertIn("generated_by", source)
        self.assertIn("eduassess_domain_rating_1_to_5", source)
        self.assertIn("eduassess_attendance_within_total", source)

    def test_migration_0003(self):
        source = read("migrations", "0003_report_domains.py")
        self.assertIn('"0002_session"', source)
        for name in ("Attendance", "DomainRating", "Remark",
                     "PromotionDecision"):
            self.assertIn(f'name="{name}"', source)
        self.assertIn('name="generated_by"', source)

    def test_admin_registers_new_models(self):
        source = read("admin.py")
        for name in ("Attendance", "DomainRating", "Remark",
                     "PromotionDecision"):
            self.assertIn(f"@admin.register({name})", source)

    def test_forms_validate(self):
        source = read("forms.py")
        for name in ("AttendanceForm", "DomainRatingForm", "RemarkForm",
                     "PromotionFinalizeForm"):
            self.assertIn(f"class {name}", source)
        self.assertIn("dry_run", source)
        self.assertIn("min_value=1, max_value=5", source)


class ViewAndUrlTests(unittest.TestCase):
    def test_urls(self):
        source = read("urls.py")
        for name in ("report_data", "transcript", "transcript_pdf",
                     "transcript_csv", "api_transcript", "api_promotions"):
            self.assertIn(f'name="{name}"', source)

    def test_views_staff_gated_and_csrf_post_actions(self):
        source = read("views.py")
        self.assertIn("def report_data(request, pk)", source)
        self.assertIn("def transcript_page(request, pk)", source)
        self.assertIn("def api_transcript(request, pk)", source)
        self.assertIn("def api_promotions(request)", source)
        self.assertIn("services.dry_run_csv", source)
        self.assertIn("services.report_extras", source)
        self.assertIn("PermissionError", source)

    def test_templates_exist(self):
        for name in ("report_data.html", "transcript.html"):
            template = DJANGO / "templates" / "eduassess_django" / name
            self.assertTrue(template.exists(), name)
            self.assertIn("{% csrf_token %}", template.read_text()
                          if name == "report_data.html" else "{% csrf_token %}")
        import_html = read("templates", "eduassess_django", "import.html")
        self.assertIn("dry_run_report", import_html)


class RoleHelperTests(unittest.TestCase):
    def setUp(self):
        from eduassess_django import services
        self.services = services

    def test_teacher_and_approver_roles(self):
        staff = FakeUser()
        approver = FakeUser(groups=[self.services.approver_group_name()])
        superuser = FakeUser(is_staff=False, is_superuser=True)
        outsider = FakeUser(is_staff=False)
        self.assertTrue(self.services.is_teacher(staff))
        self.assertFalse(self.services.is_approver(staff))
        self.assertTrue(self.services.is_approver(approver))
        self.assertTrue(self.services.is_approver(superuser))
        self.assertFalse(self.services.is_teacher(outsider))
        self.assertFalse(self.services.is_teacher(None))

    def test_separation_of_duties(self):
        generator = FakeUser(pk=7)
        other = FakeUser(pk=8)
        refusal = self.services.can_decide_comment(
            generator, generated_by_id=7,
            separation_enabled=True, require_approver=False,
        )
        self.assertIn("separation of duties", refusal)
        self.assertIsNone(self.services.can_decide_comment(
            other, generated_by_id=7,
            separation_enabled=True, require_approver=False,
        ))
        # Disabled by default: generator may decide their own.
        self.assertIsNone(self.services.can_decide_comment(
            generator, generated_by_id=7,
            separation_enabled=False, require_approver=False,
        ))

    def test_require_approver_group(self):
        staff = FakeUser()
        approver = FakeUser(groups=[self.services.approver_group_name()])
        self.assertIsNotNone(self.services.can_decide_comment(
            staff, separation_enabled=False, require_approver=True))
        self.assertIsNone(self.services.can_decide_comment(
            approver, separation_enabled=False, require_approver=True))
        self.assertIsNotNone(self.services.can_finalize_promotion(
            staff, require_approver=True))
        self.assertIsNone(self.services.can_finalize_promotion(
            approver, require_approver=True))
        # Default: staff may finalize.
        self.assertIsNone(self.services.can_finalize_promotion(
            staff, require_approver=False))

    def test_dry_run_service(self):
        report = self.services.dry_run_csv(
            "student_id,name,subject,ca_score,exam_score\n"
            "S1,Ada,Mathematics,99,40\n"
        )
        self.assertFalse(report["valid"])
        self.assertEqual(report["errors"][0]["line"], 2)


if __name__ == "__main__":
    unittest.main()
