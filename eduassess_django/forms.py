"""Forms for the EduAssess staff views.

All state-changing views are POST-only and rendered with Django's
CSRF token; these forms carry the validation for uploads/decisions.
"""
from django import forms

from . import services
from .models import DEFAULT_TERM

MAX_CSV_BYTES = 5 * 1024 * 1024  # 5 MiB is generous for a class CSV.


class CSVImportForm(forms.Form):
    """Upload a scores CSV in the core ``eduassess.csv_io`` format."""

    csv_file = forms.FileField(
        label="Scores CSV",
        help_text=(
            "Columns: student_id,name,class_name,subject,ca_score,"
            "exam_score,ca_max,exam_max,term,session (ca_max/exam_max/"
            "term/session optional; CSV term/session win over the "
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
            raise forms.ValidationError("CSV file is too large (maximum 5 MiB).")
        name = (upload.name or "").lower()
        if name and not name.endswith(".csv"):
            raise forms.ValidationError("Please upload a .csv file.")
        return upload

    def clean_term(self):
        return services.normalise_term(self.cleaned_data["term"])

    def clean_session(self):
        return services.normalise_session(self.cleaned_data["session"])


class GenerateCommentForm(forms.Form):
    """Request an AI comment suggestion for a term (teacher-gated)."""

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
