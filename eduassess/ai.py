"""AI report comments with teacher-in-the-loop safeguards.

Design rules enforced in code, not just documented:

* No student name, ID or class is ever placed in the provider payload.
* The provider must return structured JSON; anything else is rejected.
* Numbers in the comment must match the student's real scores -- the
  model may not invent marks.
* A suggestion is ``pending`` until a teacher approves (optionally after
  editing) or rejects it. Only approved text may be saved/printed.
* With no API key configured the state is honestly ``not_configured``;
  no fake comment is substituted.
"""
from __future__ import annotations

import json
import os
import re
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Protocol

from .gradebook import StudentResult

ENV_API_KEY = "EDUASSESS_AI_API_KEY"
ENV_BASE_URL = "EDUASSESS_AI_BASE_URL"
ENV_MODEL = "EDUASSESS_AI_MODEL"
DEFAULT_BASE_URL = "https://api.openai.com/v1"


class AINotConfigured(RuntimeError):
    pass


class InvalidAIOutput(ValueError):
    pass


def build_provider_payload(result: StudentResult) -> dict:
    """Build the ONLY data sent to a provider. Contains no PII."""
    return {
        "subjects": [
            {"subject": s.subject, "total": s.total, "grade": s.grade}
            for s in result.subjects
        ],
        "average": result.average,
        "position": result.position,
        "instruction": (
            "Write a short, encouraging report-card comment for a teacher to review. "
            "Use only the scores given. Do not invent marks, rankings, behaviour, "
            "attendance or personal details. Return JSON only: "
            '{"comment": str, "strengths": [subject names], "next_steps": [str]}'
        ),
    }


@dataclass(frozen=True)
class CommentSuggestion:
    comment: str
    strengths: tuple[str, ...]
    next_steps: tuple[str, ...]


_NUMBER = re.compile(r"\d+(?:\.\d+)?")


def parse_and_validate(raw: str, result: StudentResult) -> CommentSuggestion:
    try:
        data = json.loads(raw)
    except (TypeError, json.JSONDecodeError) as exc:
        raise InvalidAIOutput("provider did not return valid JSON") from exc
    if not isinstance(data, dict):
        raise InvalidAIOutput("provider output must be a JSON object")
    comment = data.get("comment")
    strengths = data.get("strengths", [])
    next_steps = data.get("next_steps", [])
    if not isinstance(comment, str) or not comment.strip():
        raise InvalidAIOutput("comment must be a non-empty string")
    if len(comment) > 600:
        raise InvalidAIOutput("comment exceeds 600 characters")
    if not isinstance(strengths, list) or not all(isinstance(s, str) for s in strengths):
        raise InvalidAIOutput("strengths must be a list of subject names")
    if not isinstance(next_steps, list) or not all(isinstance(s, str) for s in next_steps):
        raise InvalidAIOutput("next_steps must be a list of strings")

    known_subjects = {s.subject for s in result.subjects}
    unknown = set(strengths) - known_subjects
    if unknown:
        raise InvalidAIOutput(f"strengths mention unknown subjects: {sorted(unknown)}")

    allowed_numbers = {result.average}
    for s in result.subjects:
        allowed_numbers.add(s.total)
    if result.position is not None:
        allowed_numbers.add(float(result.position))
    for token in _NUMBER.findall(comment):
        value = float(token)
        if not any(abs(value - allowed) < 0.51 for allowed in allowed_numbers):
            raise InvalidAIOutput(
                f"comment mentions number {token} which does not match any real score"
            )
    return CommentSuggestion(comment.strip(), tuple(strengths), tuple(next_steps))


class Provider(Protocol):
    def complete(self, payload: dict) -> str:
        """Return raw structured-JSON text for the payload."""
        ...


class MockProvider:
    """Deterministic offline provider for tests, demos and evaluation."""

    def complete(self, payload: dict) -> str:
        subjects = sorted(payload["subjects"], key=lambda s: -s["total"])
        if not subjects:
            return json.dumps({"comment": "No scores recorded yet.", "strengths": [], "next_steps": []})
        best, weakest = subjects[0], subjects[-1]
        comment = (
            f"A solid term with an average of {payload['average']}. "
            f"Strongest work in {best['subject']} ({best['total']}). "
            f"Keep building consistency in {weakest['subject']}."
        )
        return json.dumps({
            "comment": comment,
            "strengths": [best["subject"]],
            "next_steps": [f"Regular practice in {weakest['subject']}"],
        })


class OpenAICompatibleProvider:
    """Adapter for any OpenAI-compatible chat-completions endpoint.

    The API key is read from the environment only -- never pass or store
    it in code, config files or the database.
    """

    def __init__(self, api_key: str | None = None, base_url: str | None = None,
                 model: str | None = None, timeout: float = 30.0):
        self.api_key = api_key or os.environ.get(ENV_API_KEY)
        self.base_url = (base_url or os.environ.get(ENV_BASE_URL) or DEFAULT_BASE_URL).rstrip("/")
        self.model = model or os.environ.get(ENV_MODEL)
        self.timeout = timeout
        if not self.api_key:
            raise AINotConfigured(
                f"AI is not configured: set {ENV_API_KEY} in the environment to enable it."
            )
        if not self.model:
            raise AINotConfigured(
                f"AI is not configured: set {ENV_MODEL} in the environment to enable it."
            )

    def complete(self, payload: dict) -> str:
        body = json.dumps({
            "model": self.model,
            "messages": [
                {"role": "system", "content": "You draft report-card comments for teacher review. JSON only."},
                {"role": "user", "content": json.dumps(payload)},
            ],
            "response_format": {"type": "json_object"},
        }).encode()
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions", data=body, method="POST",
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {self.api_key}"},
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            data = json.loads(response.read().decode())
        return data["choices"][0]["message"]["content"]


def provider_from_env() -> Provider:
    return OpenAICompatibleProvider()


@dataclass
class AuditRecord:
    action: str  # suggested | approved | edited_and_approved | rejected
    actor: str
    text: str
    at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


@dataclass
class CommentWorkflow:
    """Teacher gate: a suggestion cannot be used until approved."""

    result: StudentResult
    suggestion: CommentSuggestion | None = None
    status: str = "not_configured"  # not_configured|pending|approved|rejected
    approved_text: str | None = None
    audit: list[AuditRecord] = field(default_factory=list)

    def suggest(self, provider: Provider | None) -> str:
        if provider is None:
            self.status = "not_configured"
            return self.status
        payload = build_provider_payload(self.result)
        self.suggestion = parse_and_validate(provider.complete(payload), self.result)
        self.status = "pending"
        self.approved_text = None
        self.audit.append(AuditRecord("suggested", "ai-provider", self.suggestion.comment))
        return self.status

    def approve(self, teacher: str, edited_text: str | None = None) -> str:
        if self.status != "pending" or self.suggestion is None:
            raise RuntimeError(f"cannot approve a comment in state {self.status!r}")
        if not teacher.strip():
            raise ValueError("approving teacher must be identified")
        text = (edited_text or self.suggestion.comment).strip()
        if not text:
            raise ValueError("approved text must not be empty")
        action = "edited_and_approved" if edited_text and text != self.suggestion.comment else "approved"
        self.approved_text = text
        self.status = "approved"
        self.audit.append(AuditRecord(action, teacher, text))
        return text

    def reject(self, teacher: str) -> None:
        if self.status != "pending":
            raise RuntimeError(f"cannot reject a comment in state {self.status!r}")
        self.status = "rejected"
        self.approved_text = None
        self.audit.append(AuditRecord("rejected", teacher, self.suggestion.comment if self.suggestion else ""))

    def require_approved_text(self) -> str:
        if self.status != "approved" or not self.approved_text:
            raise RuntimeError("comment is not teacher-approved; it must not be saved or printed")
        return self.approved_text
