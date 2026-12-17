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
