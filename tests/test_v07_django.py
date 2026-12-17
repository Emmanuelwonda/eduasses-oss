"""v0.7 Django layer: score grid, XLSX, backup/restore, audit, health,
school settings.

Runs without Django installed (like earlier Django tests):
source-level assertions for models/migration/admin/views/urls/forms/
templates/commands, plus direct tests of the pure helpers (grid cell
validation, settings validation, backup envelope, XLSX row builders,
audit CSV). XLSX round-trip checks skip gracefully if the core
``eduassess.xlsx_io`` module is absent.
"""
import importlib.util
import pathlib
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
DJANGO = ROOT / "eduassess_django"
HAS_XLSX = importlib.util.find_spec("eduassess.xlsx_io") is not None


def read(*parts):
    return DJANGO.joinpath(*parts).read_text(encoding="utf-8")


class ModelAndMigrationTests(unittest.TestCase):
    def test_school_settings_model(self):
        source = read("models.py")
        self.assertIn("class SchoolSettings(models.Model):", source)
        for field in ("ca_weight", "exam_weight", "ca_max", "exam_max",
                      "grade_bands", "domain_traits", "promotion_rules",
                      "updated_by"):
            self.assertIn(field, source)
        # Singleton enforcement + read-never-writes loader.
        self.assertIn("self.pk = 1", source)
        self.assertIn("def load(cls):", source)
        self.assertIn("school_settings_errors", source)
        self.assertIn('related_name="eduassess_school_settings"', source)

    def test_migration_0006(self):
        source = read("migrations", "0006_school_settings.py")
        self.assertIn('"0005_guardian_api_outbox"', source)
        self.assertIn("swappable_dependency(settings.AUTH_USER_MODEL)", source)
        self.assertIn('name="SchoolSettings"', source)
        for field in ("ca_weight", "exam_weight", "ca_max", "exam_max",
                      "grade_bands", "domain_traits", "promotion_rules",
                      "updated_by", "created_at", "updated_at"):
            self.assertIn(f'"{field}"', source)

    def test_admin_registers_school_settings_singleton(self):
        source = read("admin.py")
        self.assertIn("@admin.register(SchoolSettings)", source)
        self.assertIn("SchoolSettings.objects.exists()", source)


class ServiceSourceTests(unittest.TestCase):
    def test_service_functions_exist(self):
        source = read("services.py")
        for name in ("validate_grade_bands", "validate_domain_traits",
                     "validate_promotion_rules", "school_settings_errors",
                     "clean_school_settings", "effective_school_settings",
                     "grading_config", "score_maximums",
                     "save_school_settings", "parse_score_cell",
                     "validate_score_grid_entries", "score_grid_rows",
                     "save_score_grid", "broadsheet_xlsx_rows",
                     "results_xlsx_rows", "is_xlsx_upload", "dry_run_xlsx",
                     "export_backup", "validate_backup_payload",
                     "import_backup", "audit_entries", "audit_actions",
                     "audit_csv_text", "ai_configured", "health_status"):
            self.assertIn(f"def {name}(", source)

    def test_settings_resolution_order_documented_and_wired(self):
        source = read("services.py")
        for setting in ("EDUASSESS_CA_WEIGHT", "EDUASSESS_EXAM_WEIGHT",
                        "EDUASSESS_CA_MAX", "EDUASSESS_EXAM_MAX",
                        "EDUASSESS_GRADE_BANDS", "EDUASSESS_DOMAIN_TRAITS",
                        "EDUASSESS_PROMOTION_RULES"):
            self.assertIn(setting, source)
        # Existing computations now read effective settings.
        self.assertIn("config or grading_config()", source)
        self.assertIn('effective_school_settings()["domain_traits"]', source)
        self.assertIn('effective_school_settings()["promotion_rules"]', source)

    def test_backup_excludes_secrets(self):
        from eduassess_django import services

        excluded = " ".join(services.BACKUP_EXCLUDED).lower()
        for word in ("api_keys", "guardian", "notification",
                     "password", "credential"):
            self.assertIn(word, excluded)
        self.assertEqual(services.BACKUP_SCHEMA_VERSION, 1)
        source = read("services.py")
        # Export never touches the secret-bearing models.
        export_body = source.split("def export_backup")[1].split(
            "def validate_backup_payload")[0]
        for model in ("ApiKey", "GuardianAccessLink", "NotificationOutbox"):
            self.assertNotIn(model, export_body)
        for secret_field in ("token_hash", "key_hash", "recipient"):
            self.assertNotIn(secret_field, export_body)

    def test_audit_actions(self):
        source = read("services.py")
        for action in ("score_grid_saved", "school_settings_updated",
                       "backup_imported", "xlsx_import"):
            self.assertIn(action, source)

    def test_health_never_returns_key(self):
        source = read("services.py")
        health_body = source.split("def health_status")[1]
        self.assertIn('"ai_configured": ai_configured()', health_body)
        self.assertIn('"db_ok": db_ok', health_body)
        self.assertIn('"pending_approvals"', health_body)
        self.assertNotIn("ENV_API_KEY", health_body)

    def test_management_commands(self):
        export = read("management", "commands", "export_backup.py")
        self.assertIn("class Command(BaseCommand):", export)
        self.assertIn('"--output"', export)
        self.assertIn('"--no-audit"', export)
        self.assertIn("export_backup(include_audit=", export)
        restore = read("management", "commands", "import_backup.py")
        self.assertIn('"--apply"', restore)
        self.assertIn('"--dry-run"', restore)
        self.assertIn("dry_run=not options[\"apply\"]", restore)


class ViewUrlFormTemplateTests(unittest.TestCase):
    def test_urls(self):
        source = read("urls.py")
        for route, name in (
            ('"score-grid/"', "score_grid"),
            ('"broadsheet.xlsx"', "broadsheet_xlsx"),
            ('"results.xlsx"', "results_xlsx"),
            ('"backup/"', "backup"),
            ('"backup/download/"', "backup_download"),
            ('"audit/"', "audit_log"),
            ('"audit.csv"', "audit_csv"),
            ('"school-settings/"', "school_settings"),
            ('"api/health/"', "api_health"),
        ):
            self.assertIn(route, source)
            self.assertIn(f'name="{name}"', source)

    def test_views_staff_gated_and_csrf(self):
        source = read("views.py")
        for view in ("score_grid", "broadsheet_xlsx", "results_xlsx",
                     "backup_page", "backup_download", "audit_log_page",
                     "audit_csv", "school_settings_page"):
            self.assertIn(f"@staff_required\ndef {view}(", source)
        self.assertIn('@api_auth_required("read")\ndef api_health(', source)
        self.assertIn("services.XLSX_CONTENT_TYPE", source)
        self.assertIn("from eduassess.xlsx_io import write_xlsx", source)
        self.assertIn("from eduassess.xlsx_io import import_students_xlsx",
                      source)
        self.assertIn("services.is_xlsx_upload(upload.name, raw)", source)
        self.assertIn('source="xlsx"', source)
        self.assertIn("services.import_backup(", source)
        self.assertIn("dry_run=not apply", source)

    def test_forms(self):
        source = read("forms.py")
        for form in ("SchoolSettingsForm", "BackupRestoreForm",
                     "AuditFilterForm"):
            self.assertIn(f"class {form}(forms.Form):", source)
        self.assertIn('name.endswith((".csv", ".xlsx"))', source)
        self.assertIn("school_settings_errors", source)
        self.assertIn("I reviewed the dry-run report", source)

    def test_templates_and_nav(self):
        grid = read("templates", "eduassess_django", "score_grid.html")
        self.assertIn("{% csrf_token %}", grid)
        self.assertIn('inputmode="decimal"', grid)
        self.assertIn("ca_{{ row.student_pk }}", grid)
        self.assertIn("exam_{{ row.student_pk }}", grid)
        self.assertIn("never treated as zero", grid)
        self.assertIn("report.errors", grid)
        backup = read("templates", "eduassess_django", "backup.html")
        self.assertIn("{% csrf_token %}", backup)
        self.assertIn("excluded", backup)
        self.assertIn("Dry-run report", backup)
        audit = read("templates", "eduassess_django", "audit.html")
        self.assertIn("audit_csv", audit)
        settings_page = read(
            "templates", "eduassess_django", "school_settings.html")
        self.assertIn("{% csrf_token %}", settings_page)
        base = read("templates", "eduassess_django", "base.html")
        for name in ("score_grid", "audit_log", "backup",
                     "school_settings"):
            self.assertIn(f"eduassess:{name}", base)
        broadsheet = read(
            "templates", "eduassess_django", "broadsheet.html")
        self.assertIn("broadsheet_xlsx", broadsheet)
        results = read("templates", "eduassess_django", "results.html")
        self.assertIn("results_xlsx", results)


class ScoreGridPureTests(unittest.TestCase):
    def setUp(self):
        from eduassess_django import services

        self.services = services

    def test_parse_score_cell(self):
        parse = self.services.parse_score_cell
        self.assertEqual(parse("", 40), (None, None))
        self.assertEqual(parse("  ", 40), (None, None))
        self.assertEqual(parse(None, 40), (None, None))
        self.assertEqual(parse("0", 40), (0.0, None))  # explicit zero ok
        self.assertEqual(parse("39.5", 40), (39.5, None))
        self.assertEqual(parse(40, 40), (40.0, None))
        for raw in ("abc", "-1", "41", "nan", "inf", True):
            value, error = parse(raw, 40, "CA score")
            self.assertIsNone(value, raw)
            self.assertTrue(error, raw)

    def entry(self, pk, ca, exam, existing_ca=None, existing_exam=None):
        return {
            "student_pk": pk, "student_id": f"SYN-{pk}",
            "name": f"Synthetic {pk}", "ca": ca, "exam": exam,
            "existing_ca": existing_ca, "existing_exam": existing_exam,
        }

    def test_grid_partial_save_and_blank_rules(self):
        outcome = self.services.validate_score_grid_entries([
            self.entry(1, "30", "50"),                    # valid new
            self.entry(2, "", ""),                        # skipped
            self.entry(3, "99", "50"),                    # ca too high
            self.entry(4, "x", "50"),                     # ca not numeric
            self.entry(5, "", "50"),                      # half new row
            self.entry(6, "", "55", 20.0, 40.0),          # keep existing ca
            self.entry(7, "0", "0"),                      # explicit zeros
        ], ca_max=40, exam_max=60)
        self.assertEqual(
            [row["student_pk"] for row in outcome["valid"]], [1, 6, 7])
        self.assertEqual(outcome["skipped"], 1)
        self.assertEqual(
            [(e["student_pk"], e["field"]) for e in outcome["errors"]],
            [(3, "ca"), (4, "ca"), (5, "ca")],
        )
        kept = outcome["valid"][1]
        self.assertEqual((kept["ca_score"], kept["exam_score"]), (20.0, 55.0))
        for error in outcome["errors"]:
            self.assertTrue(error["name"])
            self.assertTrue(error["message"])


class SchoolSettingsPureTests(unittest.TestCase):
    def setUp(self):
        from eduassess_django import services

        self.services = services

    def test_defaults_effective_without_django(self):
        effective = self.services.effective_school_settings()
        self.assertEqual(effective["ca_weight"], 40.0)
        self.assertEqual(effective["exam_weight"], 60.0)
        self.assertEqual(effective["ca_max"], 40.0)
        self.assertEqual(effective["exam_max"], 60.0)
        self.assertEqual(effective["source"], "defaults")
        self.assertEqual(effective["grade_bands"][0]["label"], "A")
        self.assertEqual(self.services.score_maximums(), (40.0, 60.0))
        config = self.services.grading_config()
        self.assertEqual((config.ca_weight, config.exam_weight), (40.0, 60.0))

    def test_weights_must_sum_100(self):
        errors = self.services.school_settings_errors(
            {"ca_weight": 30, "exam_weight": 60})
        self.assertIn("exam_weight", errors)
        self.assertEqual(self.services.school_settings_errors(
            {"ca_weight": 30, "exam_weight": 70}), {})
        errors = self.services.school_settings_errors({"ca_max": 0})
        self.assertIn("ca_max", errors)

    def test_grade_bands_validation(self):
        validate = self.services.validate_grade_bands
        self.assertEqual(validate([]), [])
        bands = validate([
            {"label": "A", "minimum": 70, "maximum": 100},
            ["B", 60, 69.99],
        ])
        self.assertEqual(bands[1],
                         {"label": "B", "minimum": 60.0, "maximum": 69.99})
        for bad in (
            [{"label": "B", "minimum": 60, "maximum": 69.99},
             {"label": "A", "minimum": 70, "maximum": 100}],   # unsorted
            [{"label": "A", "minimum": 70, "maximum": 100},
             {"label": "B", "minimum": 60, "maximum": 70}],    # overlap
            [{"label": "A", "minimum": 70, "maximum": 101}],   # >100
            [{"label": "", "minimum": 70, "maximum": 100}],    # no label
            [{"label": "A", "minimum": 90, "maximum": 80}],    # min>max
            [{"label": "A", "minimum": 70, "maximum": 100},
             {"label": "A", "minimum": 60, "maximum": 69}],    # dup label
        ):
            with self.assertRaises(ValueError, msg=str(bad)):
                validate(bad)

    def test_domain_traits_validation(self):
        validate = self.services.validate_domain_traits
        self.assertEqual(validate({}), {})
        self.assertEqual(
            validate({"affective": [" Punctuality "]}),
            {"affective": ["Punctuality"]})
        for bad in ({"affective": []}, {"affective": [""]},
                    {"affective": ["Neatness", "Neatness"]},
                    {"cognitive": ["Memory"]}, {"affective": "Neatness"}):
            with self.assertRaises(ValueError, msg=str(bad)):
                validate(bad)

    def test_promotion_rules_validation(self):
        validate = self.services.validate_promotion_rules
        self.assertEqual(validate({}), {})
        cleaned = validate({"min_average": 45, "max_failed_subjects": 1,
                            "core_subjects": ["Mathematics"]})
        self.assertEqual(cleaned["min_average"], 45.0)
        for bad in ({"min_average": 101}, {"pass_mark": -1},
                    {"max_failed_subjects": -1},
                    {"max_failed_subjects": 1.5},
                    {"core_subjects": [""]},
                    {"unknown_rule": 1}):
            with self.assertRaises(ValueError, msg=str(bad)):
                validate(bad)

    def test_clean_school_settings_raises_with_fields(self):
        with self.assertRaises(ValueError) as ctx:
            self.services.clean_school_settings(
                {"ca_weight": 10, "exam_weight": 10})
        self.assertIn("exam_weight", str(ctx.exception))


class BackupPureTests(unittest.TestCase):
    def setUp(self):
        from eduassess_django import services

        self.services = services

    def test_validate_backup_payload(self):
        validate = self.services.validate_backup_payload
        self.assertEqual(validate({
            "schema_version": 1,
            "data": {"classes": [], "school_settings": None},
        }), [])
        self.assertTrue(validate("not a dict"))
        self.assertTrue(validate({"schema_version": 2, "data": {}}))
        self.assertTrue(validate({"schema_version": 1}))
        self.assertTrue(validate({
            "schema_version": 1, "data": {"students": "oops"}}))
        self.assertTrue(validate({
            "schema_version": 1,
            "data": {"school_settings": [1, 2]}}))

    def test_audit_csv_text(self):
        entry = types.SimpleNamespace(
            created_at=None, action="score_grid_saved",
            actor_label="teacher1", actor=None, student_id=None,
            student=None, detail="saved 3",
        )
        text = self.services.audit_csv_text([entry])
        lines = text.strip().splitlines()
        self.assertEqual(
            lines[0], "created_at,action,actor,student_id,detail")
        self.assertIn("score_grid_saved,teacher1,,saved 3", lines[1])


class XlsxRowTests(unittest.TestCase):
    def setUp(self):
        from eduassess_django import services

        self.services = services
        subject = types.SimpleNamespace(
            subject="Mathematics", total=82.0, grade="A")
        self.results = [types.SimpleNamespace(
            student_id="SYN-1", name="Synthetic One", class_name="JSS 1",
            subjects=[subject], average=82.0, position=1,
            term="Term 1", session="2026/2027",
        )]

    def test_results_rows_mirror_csv_columns(self):
        rows = self.services.results_xlsx_rows(self.results)
        self.assertEqual(rows[0], [
            "student_id", "name", "class_name", "subject", "total",
            "grade", "average", "position", "term", "session"])
        self.assertEqual(rows[1][0], "SYN-1")
        self.assertEqual(rows[1][4], 82.0)

    def test_is_xlsx_upload_detection(self):
        detect = self.services.is_xlsx_upload
        self.assertTrue(detect("scores.xlsx", b"anything"))
        self.assertTrue(detect("scores.bin", b"PK\x03\x04rest"))
        self.assertFalse(detect("scores.csv", b"student_id,name"))
        self.assertFalse(detect("", b""))

    @unittest.skipUnless(HAS_XLSX, "eduassess.xlsx_io not present yet")
    def test_xlsx_write_read_round_trip_of_rows(self):
        from eduassess.xlsx_io import read_xlsx, write_xlsx

        rows = self.services.results_xlsx_rows(self.results)
        data = write_xlsx(rows, sheet_name="Results")
        self.assertTrue(data.startswith(b"PK\x03\x04"))
        back = read_xlsx(data)
        self.assertEqual(back[0], rows[0])
        self.assertEqual(back[1][0], "SYN-1")
        self.assertEqual(
            self.services.XLSX_CONTENT_TYPE,
            "application/vnd.openxmlformats-officedocument."
            "spreadsheetml.sheet")

    @unittest.skipUnless(HAS_XLSX, "eduassess.xlsx_io not present yet")
    def test_dry_run_xlsx_same_shape_as_csv(self):
        from eduassess.xlsx_io import write_xlsx

        data = write_xlsx([
            ["student_id", "name", "class_name", "subject",
             "ca_score", "exam_score", "ca_max", "exam_max",
             "term", "session"],
            ["SYN-1", "Synthetic One", "JSS 1", "Mathematics",
             30, 50, 40, 60, "Term 1", "2026/2027"],
            ["SYN-2", "Synthetic Two", "JSS 1", "Mathematics",
             99, 50, 40, 60, "Term 1", "2026/2027"],
        ])
        report = self.services.dry_run_xlsx(data)
        self.assertFalse(report["valid"])
        self.assertEqual(report["students"], 1)
        self.assertEqual(len(report["errors"]), 1)


if __name__ == "__main__":
    unittest.main()
