"""Question bank, paper assembly and MCQ marking (v1.7).

Pure, zero-dependency core. Questions are plain values supplied by
the school (typed in, or imported from the school's own CSV) --
this module ships **no** question content and presents nothing as
exam-board material. Answer keys live on the same value object, so
callers must treat :class:`BankQuestion` as staff-only data: the
question-paper renderers here never print answers or explanations,
and the marking-scheme renderers are separate functions whose
output is labelled staff-only.

Paper assembly is deterministic for a given seed: the candidate
pool for each (topic, difficulty) bucket is sorted stably, then
sampled with ``random.Random(seed)``, so the same bank + spec +
seed always produces the same paper. Asking for more questions
than a bucket holds raises :class:`InsufficientQuestionsError`
listing every shortfall -- a paper is never silently padded with
questions from the wrong topic/difficulty.
"""
from __future__ import annotations

import csv
import html
import io
import random
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "QUESTION_TYPES", "QUESTION_DIFFICULTIES", "BankQuestion",
    "Paper", "PaperSection", "InsufficientQuestionsError",
    "validate_question", "normalise_answer_key",
    "parse_questions_csv", "export_questions_csv",
    "assemble_paper", "mark_mcq",
    "render_question_paper_html", "render_question_paper_pdf",
    "render_marking_scheme_html", "render_marking_scheme_pdf",
]

QUESTION_TYPES = ("mcq", "short", "essay")
QUESTION_DIFFICULTIES = ("easy", "medium", "hard")
_DIFFICULTY_ORDER = {name: i for i, name in enumerate(QUESTION_DIFFICULTIES)}
_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_DEFAULT_COLOUR = "#1a5276"
_HEX_COLOUR = re.compile(r"^#[0-9a-fA-F]{6}$")

CSV_COLUMNS = (
    "subject", "topic", "difficulty", "type", "question",
    "options", "answer", "marks", "explanation",
)


@dataclass(frozen=True)
class BankQuestion:
    """One bank question. Staff-only: carries the answer key.

    ``options`` is MCQ-only (empty for short/essay). For MCQ,
    ``answer_key`` is the correct option letter (``"A"``, ``"B"``,
    ...); for short/essay it is the model answer / marking notes.
    """

    subject: str
    topic: str
    difficulty: str
    qtype: str
    text: str
    options: tuple = ()
    answer_key: str = ""
    marks: float = 1.0
    explanation: str = ""
    id: Any = None

    def __post_init__(self):
        object.__setattr__(self, "options", tuple(self.options or ()))


@dataclass(frozen=True)
class PaperSection:
    topic: str
    difficulty: str
    questions: tuple


@dataclass(frozen=True)
class Paper:
    """An assembled paper: ordered sections + computed total."""

    subject: str
    sections: tuple
    seed: int = 0

    @property
    def questions(self) -> tuple:
        return tuple(
            q for section in self.sections for q in section.questions
        )

    @property
    def total_marks(self) -> float:
        return round(sum(q.marks for q in self.questions), 2)

    @property
    def question_count(self) -> int:
        return len(self.questions)


class InsufficientQuestionsError(ValueError):
    """Raised when a bucket holds fewer questions than requested.

    ``shortfalls`` is a tuple of dicts with ``topic``,
    ``difficulty``, ``requested`` and ``available`` for every
    bucket that fell short.
    """

    def __init__(self, shortfalls):
        self.shortfalls = tuple(shortfalls)
        detail = "; ".join(
            f"{s['topic']} ({s['difficulty']}): requested "
            f"{s['requested']}, available {s['available']}"
            for s in self.shortfalls
        )
        super().__init__(f"Not enough questions in the bank: {detail}")


def normalise_answer_key(qtype: str, answer_key: object,
                         options: Iterable = ()) -> str:
    """Canonical answer key, or ``""`` when it cannot be one.

    MCQ: a single letter within the options range (case/space
    tolerant), or the exact text of one option, becomes its letter.
    Short/essay: the stripped model-answer text.
    """
    text = str(answer_key or "").strip()
    if qtype != "mcq":
        return text
    opts = [str(o).strip() for o in (options or ())]
    if len(text) == 1 and text.upper() in _LETTERS:
        index = _LETTERS.index(text.upper())
        return text.upper() if index < len(opts) else ""
    for index, option in enumerate(opts):
        if text and text == option:
            return _LETTERS[index]
    return ""


def validate_question(question: BankQuestion) -> list:
    """Human-readable validation errors (empty list = valid)."""
    errors = []
    if not str(question.subject or "").strip():
        errors.append("subject is required")
    if not str(question.topic or "").strip():
        errors.append("topic is required")
    if question.difficulty not in QUESTION_DIFFICULTIES:
        errors.append(
            "difficulty must be one of "
            + ", ".join(QUESTION_DIFFICULTIES)
        )
    if question.qtype not in QUESTION_TYPES:
        errors.append(
            "type must be one of " + ", ".join(QUESTION_TYPES)
        )
    if not str(question.text or "").strip():
        errors.append("question text is required")
    try:
        marks = float(question.marks)
    except (TypeError, ValueError):
        marks = 0.0
    if marks <= 0:
        errors.append("marks must be positive")
    options = [str(o).strip() for o in question.options]
    if question.qtype == "mcq":
        if len(options) < 2:
            errors.append("MCQ questions need at least 2 options")
        if any(not o for o in options):
            errors.append("MCQ options must not be empty")
        if len(set(options)) != len(options):
            errors.append("MCQ options must be distinct")
        if not normalise_answer_key(
            "mcq", question.answer_key, options
        ):
            errors.append(
                "MCQ answer must be the letter (or exact text) of "
                "one of the options"
            )
    elif question.qtype in QUESTION_TYPES:
        if options:
            errors.append(
                f"{question.qtype} questions must not have options"
            )
        if question.qtype == "short" and not str(
            question.answer_key or ""
        ).strip():
            errors.append(
                "short-answer questions need a model answer"
            )
    return errors


# ---------------------------------------------------------------------------
# CSV import/export
# ---------------------------------------------------------------------------

def parse_questions_csv(text: str):
    """Parse question-bank CSV. Returns ``(questions, errors)``.

    Header row required with the columns in :data:`CSV_COLUMNS`
    (``explanation`` may be omitted). MCQ options are separated by
    ``|``. Invalid rows are skipped and reported as
    ``"line N: ..."``; valid rows still import. Nothing here
    invents questions: every returned row came from the file.
    """
    questions, errors = [], []
    if not isinstance(text, str) or not text.strip():
        return [], ["line 1: file is empty"]
    reader = csv.DictReader(io.StringIO(text))
    headers = [
        (h or "").strip().lower() for h in (reader.fieldnames or [])
    ]
    required = [c for c in CSV_COLUMNS if c != "explanation"]
    missing = [c for c in required if c not in headers]
    if missing:
        return [], [
            "line 1: missing column(s): " + ", ".join(missing)
            + " (expected header: " + ",".join(CSV_COLUMNS) + ")"
        ]
    for line_no, raw in enumerate(reader, start=2):
        row = {
            (k or "").strip().lower(): (v or "").strip()
            for k, v in raw.items() if k
        }
        if not any(row.values()):
            continue
        qtype = row.get("type", "").lower()
        options = tuple(
            part.strip()
            for part in row.get("options", "").split("|")
            if part.strip()
        ) if qtype == "mcq" else ()
        try:
            marks = float(row.get("marks") or 1)
        except ValueError:
            errors.append(
                f"line {line_no}: marks must be a number"
            )
            continue
        question = BankQuestion(
            subject=row.get("subject", ""),
            topic=row.get("topic", ""),
            difficulty=row.get("difficulty", "").lower(),
            qtype=qtype,
            text=row.get("question", ""),
            options=options,
            answer_key=normalise_answer_key(
                qtype, row.get("answer", ""), options
            ) or row.get("answer", ""),
            marks=marks,
            explanation=row.get("explanation", ""),
        )
        row_errors = validate_question(question)
        if row_errors:
            errors.append(
                f"line {line_no}: " + "; ".join(row_errors)
            )
            continue
        questions.append(question)
    return questions, errors


def export_questions_csv(questions: Iterable[BankQuestion]) -> str:
    """Question-bank CSV (staff-only: includes answer keys)."""
    from .security import escape_csv_cell

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(CSV_COLUMNS)
    for q in questions:
        writer.writerow([
            escape_csv_cell(value) for value in (
                q.subject, q.topic, q.difficulty, q.qtype, q.text,
                " | ".join(q.options), q.answer_key,
                f"{float(q.marks):g}", q.explanation,
            )
        ])
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# Paper assembly + MCQ marking
# ---------------------------------------------------------------------------

def _bucket_sort_key(question: BankQuestion):
    return (
        str(question.id) if question.id is not None else "",
        question.text.lower(),
    )


def assemble_paper(questions, spec, seed: int = 0,
                   subject: str = "") -> Paper:
    """Assemble a paper from ``questions`` per ``spec``.

    ``spec`` is an iterable of ``(topic, difficulty, count)``
    triples (or dicts with those keys), in paper order. Selection
    within each bucket is deterministic for ``seed``. Raises
    :class:`InsufficientQuestionsError` listing every shortfall,
    and ``ValueError`` for a malformed spec.
    """
    pool = list(questions)
    sections = []
    shortfalls = []
    used_ids = set()
    rng = random.Random(seed)
    for entry in spec:
        if isinstance(entry, Mapping):
            topic = str(entry.get("topic", "")).strip()
            difficulty = str(entry.get("difficulty", "")).strip().lower()
            count = entry.get("count")
        else:
            topic, difficulty, count = entry
            topic = str(topic).strip()
            difficulty = str(difficulty).strip().lower()
        if not topic:
            raise ValueError("paper spec topic must not be empty")
        if difficulty not in QUESTION_DIFFICULTIES:
            raise ValueError(
                "paper spec difficulty must be one of "
                + ", ".join(QUESTION_DIFFICULTIES)
            )
        if isinstance(count, bool) or not isinstance(count, int) \
                or count <= 0:
            raise ValueError(
                "paper spec count must be a positive whole number"
            )
        candidates = sorted(
            (
                q for q in pool
                if q.topic.strip().lower() == topic.lower()
                and q.difficulty == difficulty
                and (not subject
                     or q.subject.strip().lower()
                     == subject.strip().lower())
                and id(q) not in used_ids
            ),
            key=_bucket_sort_key,
        )
        if len(candidates) < count:
            shortfalls.append({
                "topic": topic, "difficulty": difficulty,
                "requested": count, "available": len(candidates),
            })
            continue
        chosen = rng.sample(candidates, count)
        used_ids.update(id(q) for q in chosen)
        sections.append(PaperSection(topic, difficulty, tuple(chosen)))
    if shortfalls:
        raise InsufficientQuestionsError(shortfalls)
    if not sections:
        raise ValueError("paper spec must request at least one section")
    return Paper(subject=subject, sections=tuple(sections), seed=seed)


def mark_mcq(questions, answers: Mapping):
    """Auto-mark MCQ answers. Returns ``(score, max_score, detail)``.

    ``answers`` maps question id (or index when id is None) to the
    chosen letter. Missing/invalid letters score 0 for that
    question. Non-MCQ questions are ignored here -- they are
    teacher-marked, never auto-marked.
    """
    score = 0.0
    max_score = 0.0
    detail = {}
    for index, q in enumerate(questions):
        if q.qtype != "mcq":
            continue
        key = q.id if q.id is not None else index
        max_score += float(q.marks)
        given = normalise_answer_key(
            "mcq", (answers or {}).get(key, ""), q.options
        )
        correct = normalise_answer_key("mcq", q.answer_key, q.options)
        earned = float(q.marks) if given and given == correct else 0.0
        score += earned
        detail[key] = {
            "given": given, "correct": correct, "earned": earned,
            "marks": float(q.marks),
        }
    return round(score, 2), round(max_score, 2), detail


# ---------------------------------------------------------------------------
# Renderers (paper never contains answers; scheme is staff-only)
# ---------------------------------------------------------------------------

def _branding_fields(branding):
    def read(name):
        if branding is None:
            return ""
        if isinstance(branding, Mapping):
            return str(branding.get(name) or "").strip()
        return str(getattr(branding, name, "") or "").strip()

    colour = read("primary_colour")
    if not _HEX_COLOUR.match(colour):
        colour = _DEFAULT_COLOUR
    return read("name"), read("motto"), colour


def _marks_label(marks) -> str:
    value = float(marks)
    return f"{value:g} mark" + ("" if value == 1 else "s")


def _paper_lines(paper: Paper, title: str, branding,
                 instructions: str, scheme: bool):
    school_name, motto, _colour = _branding_fields(branding)
    lines = []
    if school_name:
        lines.append((school_name, 18, True))
        if motto:
            lines.append((motto, 11, False))
    heading = title.strip() or (
        f"{paper.subject} Test" if paper.subject else "Test"
    )
    lines.append((heading + (" — Marking Scheme" if scheme else ""),
                  15, True))
    if scheme:
        lines.append((
            "STAFF ONLY: contains answers. Do not give to students.",
            11, True,
        ))
    lines.append((
        f"Total: {_marks_label(paper.total_marks)} "
        f"({paper.question_count} questions)", 11, False,
    ))
    if instructions.strip() and not scheme:
        lines.append((instructions.strip(), 11, False))
    lines.append(("", 11, False))
    number = 0
    for section in paper.sections:
        lines.append((
            f"{section.topic} ({section.difficulty})", 13, True,
        ))
        for q in section.questions:
            number += 1
            lines.append((
                f"{number}. {q.text} [{_marks_label(q.marks)}]",
                11, False,
            ))
            for index, option in enumerate(q.options):
                lines.append((
                    f"    {_LETTERS[index]}. {option}", 11, False,
                ))
            if scheme:
                answer = normalise_answer_key(
                    q.qtype, q.answer_key, q.options
                )
                if q.qtype == "mcq" and answer:
                    index = _LETTERS.index(answer)
                    answer = f"{answer}. {q.options[index]}"
                lines.append((
                    f"    Answer: {answer or '(none recorded)'}",
                    11, True,
                ))
                if q.explanation.strip():
                    lines.append((
                        f"    {q.explanation.strip()}", 11, False,
                    ))
            elif q.qtype != "mcq":
                lines.append(("    " + "_" * 60, 11, False))
        lines.append(("", 11, False))
    return lines


def _render_html(paper, title, branding, instructions, scheme):
    school_name, motto, colour = _branding_fields(branding)
    heading = title.strip() or (
        f"{paper.subject} Test" if paper.subject else "Test"
    )
    if scheme:
        heading += " — Marking Scheme"
    parts = [
        "<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">",
        f"<title>{html.escape(heading)}</title>",
        "<style>body{font-family:sans-serif;margin:2rem;"
        "line-height:1.5}h1{color:" + colour + "}"
        ".answer{font-weight:bold}.staff{border:2px solid #b00;"
        "padding:.5rem}</style></head><body>",
    ]
    if school_name:
        parts.append(f"<p><strong>{html.escape(school_name)}</strong>")
        if motto:
            parts.append(f"<br>{html.escape(motto)}")
        parts.append("</p>")
    parts.append(f"<h1>{html.escape(heading)}</h1>")
    if scheme:
        parts.append(
            "<p class=\"staff\">STAFF ONLY: contains answers. "
            "Do not give to students.</p>"
        )
    parts.append(
        f"<p>Total: {_marks_label(paper.total_marks)} "
        f"({paper.question_count} questions)</p>"
    )
    if instructions.strip() and not scheme:
        parts.append(f"<p>{html.escape(instructions.strip())}</p>")
    number = 0
    for section in paper.sections:
        parts.append(
            f"<h2>{html.escape(section.topic)} "
            f"({html.escape(section.difficulty)})</h2><ol>"
        )
        for q in section.questions:
            number += 1
            parts.append(
                f"<li value=\"{number}\">{html.escape(q.text)} "
                f"[{_marks_label(q.marks)}]"
            )
            if q.options:
                parts.append("<ol type=\"A\">")
                for option in q.options:
                    parts.append(f"<li>{html.escape(option)}</li>")
                parts.append("</ol>")
            if scheme:
                answer = normalise_answer_key(
                    q.qtype, q.answer_key, q.options
                )
                if q.qtype == "mcq" and answer:
                    index = _LETTERS.index(answer)
                    answer = f"{answer}. {q.options[index]}"
                parts.append(
                    "<p class=\"answer\">Answer: "
                    f"{html.escape(answer or '(none recorded)')}</p>"
                )
                if q.explanation.strip():
                    parts.append(
                        f"<p>{html.escape(q.explanation.strip())}</p>"
                    )
            elif q.qtype != "mcq":
                parts.append("<p>" + "_" * 60 + "</p>")
            parts.append("</li>")
        parts.append("</ol>")
    parts.append("</body></html>")
    return "".join(parts)


def render_question_paper_html(paper, title="", branding=None,
                               instructions="") -> str:
    """Printable question paper. Never contains answers."""
    return _render_html(paper, title, branding, instructions, False)


def render_marking_scheme_html(paper, title="", branding=None) -> str:
    """Staff-only marking scheme with answers/explanations."""
    return _render_html(paper, title, branding, "", True)


def render_question_paper_pdf(paper, title="", branding=None,
                              instructions="") -> bytes:
    """Question paper PDF. Never contains answers."""
    from .pdf_report import render_text_pdf

    return render_text_pdf(
        _paper_lines(paper, title, branding, instructions, False)
    )


def render_marking_scheme_pdf(paper, title="", branding=None) -> bytes:
    """Staff-only marking scheme PDF."""
    from .pdf_report import render_text_pdf

    return render_text_pdf(
        _paper_lines(paper, title, branding, "", True)
    )
