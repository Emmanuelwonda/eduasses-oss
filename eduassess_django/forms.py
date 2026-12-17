"""Forms for the EduAssess staff views.

All state-changing views are POST-only and rendered with Django's
CSRF token; these forms carry the validation for uploads/decisions.
"""
from django import forms

from . import services
from .models import DEFAULT_TERM, SchoolClass

MAX_CSV_BYTES = 5 * 1024 * 1024  # 5 MiB is generous for a class CSV.


class CSVImportForm(forms.Form):
    """Upload scores as CSV (core ``csv_io``) or XLSX (core ``xlsx_io``).

    Both formats carry the same columns and the same validation; the
    view detects XLSX by extension or ZIP magic bytes. The field
    keeps its historical ``csv_file`` name.
    """

    csv_file = forms.FileField(
        label="Scores CSV or XLSX",
        help_text=(
            "Columns: student_id,name,class_name,subject,ca_score,"
            "exam_score,ca_max,exam_max,term,session (ca_max/exam_max/"
            "term/session optional; file term/session win over the "
            "fallback values below)."
        ),
    )
    dry_run = forms.BooleanField(
        label="Dry run only (validate, import nothing)",
        required=False,
        help_text="Lists every row error without saving any data.",
    )
    term = forms.CharField(label="Fallback term", max_length=50, initial=DEFAULT_TERM)
    session = forms.CharField(
        label="Fallback session", max_length=20, required=False, initial="",
        help_text='e.g. "2026/2027". Leave blank if unspecified.',
    )

    def clean_csv_file(self):
        upload = self.cleaned_data["csv_file"]
        if upload.size > MAX_CSV_BYTES:
            raise forms.ValidationError(
                "File is too large (maximum 5 MiB)."
            )
        name = (upload.name or "").lower()
        if name and not name.endswith((".csv", ".xlsx")):
            raise forms.ValidationError(
                "Please upload a .csv or .xlsx file."
            )
        return upload

    def clean_term(self):
        return services.normalise_term(self.cleaned_data["term"])

    def clean_session(self):
        return services.normalise_session(self.cleaned_data["session"])


class GenerateCommentForm(forms.Form):
    """Request a comment suggestion for a term (teacher-gated).

    ``source`` (v1.1, additive): ``"ai"`` (default, the historical
    behaviour) asks the configured AI/mock provider; ``"template"``
    builds a deterministic template comment with no AI call, so it
    works when no provider is configured. Either way the suggestion
    is pending until a teacher approves it.
    """

    source = forms.ChoiceField(
        label="Comment source", required=False, initial="ai",
        choices=[("ai", "AI provider (or mock)"),
                 ("template", "Template (no AI)")],
        help_text="Template comments need no AI provider and are "
                  "still pending teacher approval.",
    )
    term = forms.CharField(label="Term", max_length=50, initial=DEFAULT_TERM)
    session = forms.CharField(label="Session", max_length=20, required=False, initial="")
    style = forms.ChoiceField(
        label="Comment style", required=False,
        choices=[("", "School default"), ("concise", "Concise"),
                 ("detailed", "Detailed"), ("encouraging", "Encouraging")],
    )
    language = forms.CharField(
        label="Language code", max_length=20, required=False, initial="",
        help_text="BCP-47 code, e.g. en. Blank = school default. "
                  "Non-English output is untested; teacher review applies.",
    )

    def clean_source(self):
        return self.cleaned_data.get("source") or "ai"

    def clean_term(self):
        return services.normalise_term(self.cleaned_data["term"])

    def clean_session(self):
        return services.normalise_session(self.cleaned_data["session"])


class BulkGenerateForm(forms.Form):
    """Bulk-generate pending comment suggestions for one class (v1.1).

    Only students with scores in the period and no pending/approved/
    edited comment for it are generated for; re-running is idempotent.
    ``dry_run`` reports the counts and writes nothing. Nothing is
    ever auto-approved.
    """

    school_class = forms.ModelChoiceField(
        label="Class", queryset=SchoolClass.objects.all(),
    )
    term = forms.CharField(label="Term", max_length=50, initial=DEFAULT_TERM)
    session = forms.CharField(label="Session", max_length=20, required=False, initial="")
    source = forms.ChoiceField(
        label="Comment source", required=False, initial="ai",
        choices=[("ai", "AI provider (or mock)"),
                 ("template", "Template (no AI)")],
    )
    dry_run = forms.BooleanField(
        label="Dry run only (count, generate nothing)",
        required=False,
    )

    def clean_source(self):
        return self.cleaned_data.get("source") or "ai"

    def clean_term(self):
        return services.normalise_term(self.cleaned_data["term"])

    def clean_session(self):
        return services.normalise_session(self.cleaned_data["session"])


class VerifyReportForm(forms.Form):
    """Check a printed report verification code (v1.1, staff only).

    The answer is match/no-match only; the code itself is never
    stored or logged.
    """

    student_id = forms.CharField(
        label="Student ID", max_length=64,
        help_text="The school student ID printed on the report card.",
    )
    term = forms.CharField(label="Term", max_length=50, initial=DEFAULT_TERM)
    session = forms.CharField(label="Session", max_length=20, required=False, initial="")
    code = forms.CharField(
        label="Verification code", max_length=64,
        help_text="As printed on the report card, e.g. EA-XXXX-XXXX-XXXX.",
    )

    def clean_term(self):
        return services.normalise_term(self.cleaned_data["term"])

    def clean_session(self):
        return services.normalise_session(self.cleaned_data["session"])


class CommentDecisionForm(forms.Form):
    """Approve, edit-and-approve, or reject a pending suggestion."""

    action = forms.ChoiceField(
        choices=[
            (services.ACTION_APPROVE, "Approve as suggested"),
            (services.ACTION_EDIT, "Edit and approve"),
            (services.ACTION_REJECT, "Reject"),
        ]
    )
    edited_text = forms.CharField(
        label="Edited comment",
        required=False,
        widget=forms.Textarea(attrs={"rows": 4}),
        help_text="Required only when editing.",
    )

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("action") == services.ACTION_EDIT and not (
            cleaned.get("edited_text") or ""
        ).strip():
            self.add_error("edited_text", "Edited comment text must not be empty.")
        return cleaned


class AttendanceForm(forms.Form):
    """Recorded attendance counts for one term/session."""

    term = forms.CharField(label="Term", max_length=50, initial=DEFAULT_TERM)
    session = forms.CharField(label="Session", max_length=20, required=False)
    days_present = forms.IntegerField(label="Days present", min_value=0)
    days_absent = forms.IntegerField(label="Days absent", min_value=0)
    total_days = forms.IntegerField(
        label="Total school days", min_value=1,
        help_text="Days school was open; must be at least present + absent.",
    )

    def clean_term(self):
        return services.normalise_term(self.cleaned_data["term"])

    def clean_session(self):
        return services.normalise_session(self.cleaned_data["session"])

    def clean(self):
        cleaned = super().clean()
        present = cleaned.get("days_present")
        absent = cleaned.get("days_absent")
        total = cleaned.get("total_days")
        if None not in (present, absent, total) and present + absent > total:
            self.add_error(
                "total_days",
                "Days present + absent must not exceed total school days.",
            )
        return cleaned


class DomainRatingForm(forms.Form):
    """One affective/psychomotor trait rating (1-5).

    The trait must be in the school's configured list for the domain
    (``EDUASSESS_DOMAIN_TRAITS`` setting or the core examples).
    """

    term = forms.CharField(label="Term", max_length=50, initial=DEFAULT_TERM)
    session = forms.CharField(label="Session", max_length=20, required=False)
    domain = forms.ChoiceField(choices=[
        ("affective", "Affective"),
        ("psychomotor", "Psychomotor"),
    ])
    trait = forms.CharField(label="Trait", max_length=100)
    rating = forms.IntegerField(
        label="Rating (1-5)", min_value=1, max_value=5,
        help_text="Whole number from 1 (lowest) to 5 (highest).",
    )

    def clean_term(self):
        return services.normalise_term(self.cleaned_data["term"])

    def clean_session(self):
        return services.normalise_session(self.cleaned_data["session"])

    def clean(self):
        cleaned = super().clean()
        domain = cleaned.get("domain")
        trait = (cleaned.get("trait") or "").strip()
        if domain and trait:
            configured = services.domain_config().traits_for(domain)
            if trait not in configured:
                self.add_error(
                    "trait",
                    f"{trait!r} is not a configured {domain} trait. "
                    f"Configured traits: {', '.join(configured)}",
                )
            cleaned["trait"] = trait
        return cleaned


class RemarkForm(forms.Form):
    """Class-teacher or principal remark, always attributed."""

    term = forms.CharField(label="Term", max_length=50, initial=DEFAULT_TERM)
    session = forms.CharField(label="Session", max_length=20, required=False)
    role = forms.ChoiceField(choices=[
        ("class_teacher", "Class teacher"),
        ("principal", "Principal"),
    ])
    text = forms.CharField(label="Remark", widget=forms.Textarea(attrs={"rows": 3}))
    author_label = forms.CharField(
        label="Author (printed name)", max_length=200,
        help_text="e.g. Mrs A. Bello. Remarks are never printed unattributed.",
    )

    def clean_term(self):
        return services.normalise_term(self.cleaned_data["term"])

    def clean_session(self):
        return services.normalise_session(self.cleaned_data["session"])

    def clean_text(self):
        text = self.cleaned_data["text"].strip()
        if not text:
            raise forms.ValidationError("Remark text must not be empty.")
        return text

    def clean_author_label(self):
        label = self.cleaned_data["author_label"].strip()
        if not label:
            raise forms.ValidationError("The remark author must be identified.")
        return label


class PromotionFinalizeForm(forms.Form):
    """Finalize a promotion decision; review needs an override."""

    override_decision = forms.ChoiceField(
        label="Final decision (only needed to resolve a review)",
        required=False,
        choices=[
            ("", "Use the computed decision"),
            ("promoted", "Promoted"),
            ("not_promoted", "Not promoted"),
        ],
    )
    note = forms.CharField(label="Note (optional)", required=False)


class GuardianLinkForm(forms.Form):
    """Issue a time-limited guardian report link (shown once).

    The term/session the link is scoped to travel as separate
    request fields (the staff page's current period), so this form
    only carries how long the link lives and an optional label staff
    can recognise it by later (e.g. "Mother"). The raw signed link
    is displayed exactly once after issuing; only its hash is stored.
    """

    days = forms.IntegerField(
        label="Valid for (days)", min_value=1, max_value=365, initial=30,
        help_text="Between 1 and 365 days. The link stops working at "
                  "expiry, or immediately when revoked.",
    )
    label = forms.CharField(
        label="Label (optional)", max_length=100, required=False,
        help_text='Who the link is for, e.g. "Mother". Shown to staff '
                  "only, never to the guardian.",
    )

    def clean_label(self):
        return self.cleaned_data["label"].strip()


class ApiKeyForm(forms.Form):
    """Create an API key; the raw key is shown exactly once.

    ``read`` keys may call the read-only JSON endpoints; ``generate``
    keys may additionally request AI comment suggestions (which still
    stay pending until a teacher approves them). Only the key's hash
    is stored, so a lost key must be revoked and replaced.
    """

    name = forms.CharField(
        label="Key name", max_length=100,
        help_text="What this key is for, e.g. the integration using it.",
    )
    scope = forms.ChoiceField(
        label="Scope",
        choices=[
            ("read", "Read only"),
            ("generate", "Read + generate comment suggestions"),
        ],
        initial="read",
    )

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        if not name:
            raise forms.ValidationError("Give the key a name.")
        return name


class NotificationForm(forms.Form):
    """Queue a "report is ready" notification for one student.

    Queueing only records the message in the outbox; EduAssess ships
    no email/SMS/WhatsApp sender, so nothing is delivered until the
    host school connects its own sending service.
    """

    student_id = forms.IntegerField(
        label="Student (database ID)", min_value=1,
        help_text="The numeric ID from the student's page URL, not the "
                  "school student_id.",
    )
    channel = forms.ChoiceField(
        label="Channel",
        choices=[
            ("email", "Email"),
            ("sms", "SMS"),
            ("whatsapp", "WhatsApp"),
        ],
    )
    recipient = forms.CharField(
        label="Recipient", max_length=254,
        help_text="Email address or phone number, matching the channel.",
    )
    term = forms.CharField(label="Term", max_length=50, initial=DEFAULT_TERM)
    session = forms.CharField(label="Session", max_length=20, required=False)

    def clean_recipient(self):
        recipient = self.cleaned_data["recipient"].strip()
        if not recipient:
            raise forms.ValidationError("A recipient is required.")
        return recipient

    def clean_term(self):
        return services.normalise_term(self.cleaned_data["term"])

    def clean_session(self):
        return services.normalise_session(self.cleaned_data["session"])


MAX_BACKUP_BYTES = 20 * 1024 * 1024  # 20 MiB is generous for a school JSON.


class SchoolSettingsForm(forms.Form):
    """Edit the SchoolSettings singleton (v0.7).

    JSON fields are edited as text and validated by
    ``services.school_settings_errors`` -- the same rules the model
    and backup restore use. Blank JSON means "fall back" for that
    piece (Django settings, then core defaults). v0.8 branding/layout
    fields are validated by the core branding classes via the same
    service function (hex colour, logo URL, layout name).
    """

    ca_weight = forms.FloatField(
        label="CA weight (%)", min_value=0, max_value=100,
        help_text="CA weight + exam weight must equal 100.",
    )
    exam_weight = forms.FloatField(
        label="Exam weight (%)", min_value=0, max_value=100,
    )
    ca_max = forms.FloatField(
        label="CA maximum mark", min_value=0,
        help_text="Highest CA mark the score grid accepts.",
    )
    exam_max = forms.FloatField(
        label="Exam maximum mark", min_value=0,
        help_text="Highest exam mark the score grid accepts.",
    )
    grade_bands = forms.CharField(
        label="Grade bands (JSON)",
        required=False,
        widget=forms.Textarea(attrs={"rows": 8}),
        help_text=(
            '[{"label": "A", "minimum": 70, "maximum": 100}, ...], '
            "highest band first, no overlaps, within 0..100. "
            "Blank = core example bands."
        ),
    )
    domain_traits = forms.CharField(
        label="Domain traits (JSON)",
        required=False,
        widget=forms.Textarea(attrs={"rows": 6}),
        help_text=(
            '{"affective": [...], "psychomotor": [...]}. Blank = '
            "EDUASSESS_DOMAIN_TRAITS setting / core examples."
        ),
    )
    # --- v0.8 branding -------------------------------------------------
    school_name = forms.CharField(
        label="School name", max_length=120, required=False,
        help_text="Printed on report cards. Blank = server setting / "
                  "'School'.",
    )
    motto = forms.CharField(label="Motto", max_length=200, required=False)
    address = forms.CharField(
        label="Address", max_length=300, required=False,
    )
    primary_colour = forms.CharField(
        label="Primary colour", max_length=20, initial="#1a5276",
        help_text="Hex colour for report/dashboard headers, e.g. "
                  "#1a5276. A warning is shown when white text on it "
                  "would miss WCAG AA contrast.",
        widget=forms.TextInput(attrs={
            "placeholder": "#1a5276", "autocomplete": "off",
            "aria-describedby": "id_primary_colour_helptext",
        }),
    )
    logo_url = forms.CharField(
        label="Logo URL", max_length=2048, required=False,
        help_text="Optional http(s) URL or relative path. Referenced "
                  "in report headers, never fetched or stored.",
        widget=forms.TextInput(attrs={"placeholder": "https://", "inputmode": "url", "autocomplete": "off"}),
    )
    # --- v0.8 report layout --------------------------------------------
    report_layout = forms.ChoiceField(
        label="Report layout",
        choices=[("classic", "Classic"), ("compact", "Compact")],
        initial="classic",
    )
    show_domains = forms.BooleanField(
        label="Show affective/psychomotor domains", required=False,
        initial=True,
    )
    show_attendance = forms.BooleanField(
        label="Show attendance", required=False, initial=True,
    )
    show_remarks = forms.BooleanField(
        label="Show remarks", required=False, initial=True,
    )
    show_promotion = forms.BooleanField(
        label="Show promotion decision", required=False, initial=True,
    )
    show_position = forms.BooleanField(
        label="Show class position", required=False, initial=True,
    )
    report_footer_text = forms.CharField(
        label="Report footer text", max_length=300, required=False,
        help_text="Optional line at the foot of every report card.",
    )
    # --- v1.5 GPA scale + intervention thresholds -------------------
    gpa_scale = forms.CharField(
        label="Grade-point scale (JSON)",
        required=False,
        widget=forms.Textarea(attrs={"rows": 6}),
        help_text=(
            '[{"label": "A", "minimum": 70, "maximum": 100, '
            '"points": 5}, ...]. Blank = core example 5.0 scale '
            "(an example, not any institution's scale -- set yours)."
        ),
    )
    intervention_rules = forms.CharField(
        label="Intervention rules (JSON)",
        required=False,
        widget=forms.Textarea(attrs={"rows": 6}),
        help_text=(
            '{"core_subjects": [...], "core_pass_mark": 40, '
            '"decline_points": 10, "attendance_min_percent": 75}. '
            "Blank = core example thresholds (no core subjects, so "
            "the below-pass rule is off until you name them)."
        ),
    )
    promotion_rules = forms.CharField(
        label="Promotion rules (JSON)",
        required=False,
        widget=forms.Textarea(attrs={"rows": 6}),
        help_text=(
            '{"min_average": 40, "max_failed_subjects": 2, '
            '"pass_mark": 40, "core_subjects": [...], '
            '"core_pass_mark": 40}. Blank = EDUASSESS_PROMOTION_RULES '
            "setting / core defaults."
        ),
    )

    def _clean_json(self, field, empty):
        import json

        raw = (self.cleaned_data.get(field) or "").strip()
        if not raw:
            return empty
        try:
            return json.loads(raw)
        except ValueError as exc:
            raise forms.ValidationError(f"Not valid JSON: {exc}")

    def clean_grade_bands(self):
        return self._clean_json("grade_bands", [])

    def clean_domain_traits(self):
        return self._clean_json("domain_traits", {})

    def clean_promotion_rules(self):
        return self._clean_json("promotion_rules", {})

    def clean_gpa_scale(self):
        return self._clean_json("gpa_scale", [])

    def clean_intervention_rules(self):
        return self._clean_json("intervention_rules", {})

    def clean(self):
        cleaned = super().clean()
        values = {
            field: cleaned.get(field)
            for field in (
                "ca_weight", "exam_weight", "ca_max", "exam_max",
                "grade_bands", "domain_traits", "promotion_rules",
                "gpa_scale", "intervention_rules",
                "school_name", "motto", "address", "primary_colour",
                "logo_url", "report_layout", "show_domains",
                "show_attendance", "show_remarks", "show_promotion",
                "show_position", "report_footer_text",
            )
            if cleaned.get(field) is not None
        }
        for field, messages in services.school_settings_errors(
            values
        ).items():
            for message in messages:
                self.add_error(field, message)
        return cleaned

    def settings_values(self) -> dict:
        """Cleaned values ready for ``services.save_school_settings``."""
        return {
            field: self.cleaned_data[field]
            for field in (
                "ca_weight", "exam_weight", "ca_max", "exam_max",
                "grade_bands", "domain_traits", "promotion_rules",
                "gpa_scale", "intervention_rules",
                "gpa_scale", "intervention_rules",
                "school_name", "motto", "address", "primary_colour",
                "logo_url", "report_layout", "show_domains",
                "show_attendance", "show_remarks", "show_promotion",
                "show_position", "report_footer_text",
            )
        }


class BackupRestoreForm(forms.Form):
    """Upload a backup JSON for dry-run validation or confirmed restore.

    Restoring is two steps on purpose: dry-run first (the default),
    review the report, then re-upload the same file with the
    confirmation ticked to apply. Nothing is stashed server-side
    between the steps.
    """

    backup_file = forms.FileField(
        label="Backup JSON",
        help_text="A backup downloaded from this page or the "
                  "export_backup management command.",
    )
    action = forms.ChoiceField(
        label="Step",
        choices=[
            ("dry_run", "Dry run only (validate, change nothing)"),
            ("apply", "Apply restore (after reviewing a dry run)"),
        ],
        initial="dry_run",
        widget=forms.RadioSelect,
    )
    confirm = forms.BooleanField(
        label="I reviewed the dry-run report and want to apply this restore",
        required=False,
    )

    def clean_backup_file(self):
        upload = self.cleaned_data["backup_file"]
        if upload.size > MAX_BACKUP_BYTES:
            raise forms.ValidationError(
                "Backup file is too large (maximum 20 MiB)."
            )
        name = (upload.name or "").lower()
        if name and not name.endswith(".json"):
            raise forms.ValidationError("Please upload a .json backup file.")
        return upload

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("action") == "apply" and not cleaned.get("confirm"):
            self.add_error(
                "confirm",
                "Tick the confirmation after reviewing a dry-run "
                "report of this same file.",
            )
        return cleaned


class AuditFilterForm(forms.Form):
    """Filters for the audit viewer / CSV export (all optional)."""

    action = forms.CharField(label="Action", max_length=50, required=False)
    actor = forms.CharField(
        label="Actor contains", max_length=200, required=False,
    )
    date_from = forms.DateField(
        label="From date", required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
        help_text="Inclusive, YYYY-MM-DD.",
    )
    date_to = forms.DateField(
        label="To date", required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
        help_text="Inclusive, YYYY-MM-DD.",
    )

    def clean(self):
        cleaned = super().clean()
        date_from = cleaned.get("date_from")
        date_to = cleaned.get("date_to")
        if date_from and date_to and date_from > date_to:
            self.add_error("date_to", "To date is before from date.")
        return cleaned
