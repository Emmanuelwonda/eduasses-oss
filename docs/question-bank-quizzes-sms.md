# Question bank, quizzes and result SMS (v1.7.0)

v1.7.0 adds a staff question bank, printable papers with separate
marking schemes, optional online quizzes taken with a one-student
access code, and result-SMS text generation. Like the rest of the
project it is built and tested with synthetic data only, has no
live school users yet, and ships **no question content**: every
question is the school's own, typed in or imported from the
school's own CSV. Nothing here is presented as WAEC, NECO, JAMB or
any other examination body's material, syllabus or standard.

## Question bank (staff only)

- Staff page `question-bank/` (with `question-bank/export.csv`
  and `question-bank/<pk>/delete/`). A question has a subject,
  topic, difficulty (`easy` / `medium` / `hard`), type (`mcq` /
  `short` / `essay`), question text, marks, an optional
  explanation, and — for MCQ — at least two distinct options.
- **Answer keys are staff-only data.** The MCQ correct letter, the
  short-answer model answer and the essay marking notes live on
  the bank row, so bank pages and the CSV export (which includes
  keys) must never be shown to students or guardians. The only
  student-facing surface is a quiz attempt, which renders question
  text and options only.
- Validation is shared between the page, the CSV import and the
  core (`eduassess.question_bank.validate_question`), so the rules
  cannot drift: MCQ answers must be the letter (or exact text) of
  one option, short answers need a model answer, and short/essay
  questions must not carry options.

### CSV import/export format

Header row required; `explanation` may be omitted:

```csv
subject,topic,difficulty,type,question,options,answer,marks,explanation
Mathematics,Fractions,easy,mcq,What is one half of 10?,3 | 5 | 10 | 20,B,2,Half of 10 is 5.
English,Comprehension,medium,short,Why did Ada smile?,,She passed.,3,
```

- MCQ options are separated by `|`; the answer may be the option
  letter (`B`, case-insensitive) or the exact text of one option.
- Invalid rows are skipped and reported per line (`line N: ...`);
  valid rows in the same file still import. A missing required
  column rejects the whole file with the expected header named.
- The export (`question-bank/export.csv`) is staff-only because it
  includes answer keys, and cells are escaped against spreadsheet
  formula injection like every other CSV export. Exporting and
  re-importing round-trips (a formula-looking cell gains its
  protective leading quote, as documented for other exports).

## Papers and marking schemes

- Staff assemble a quiz/paper at `quizzes/` from a spec of
  (topic, difficulty, count) buckets for one subject. Selection
  within each bucket is **deterministic for the recorded seed**:
  the same bank, spec and seed always produce the same paper, so a
  paper can be reproduced and audited. A different seed may pick
  different questions.
- If a bucket holds fewer questions than requested, assembly
  fails and lists **every** shortfall (topic, difficulty,
  requested, available). A paper is never silently padded with
  questions from the wrong topic or difficulty, and no question
  appears twice on one paper.
- Marks, question type and the correct answer are snapshotted onto
  the quiz at assembly time, so later bank edits cannot change a
  paper already printed or an attempt already marked.
- **Paper vs marking scheme are separate documents.**
  `quizzes/<pk>/paper/` and `quizzes/<pk>/paper.pdf` contain the
  questions and options only — never answers, model answers or
  explanations. `quizzes/<pk>/scheme/` and
  `quizzes/<pk>/scheme.pdf` contain the answers and explanations
  and are labelled **STAFF ONLY**. Keep the scheme away from
  students; printing both from the same screen is a staff
  responsibility the labelling can only support, not enforce.

## Online quizzes

- Online attempts are **off until staff enable them** on the quiz.
  Students have **no accounts**: staff issue a one-student access
  code for a specific attempt, only a hash of the code is stored
  (the code itself is shown once, at issue), and the code opens
  exactly that attempt at `quiz/<code>/` and nothing else. Treat
  codes like passwords — anyone holding a code can sit that
  attempt.
- **One attempt per code by default**: once submitted, an attempt
  cannot be re-sat with the same code. Issuing a fresh attempt is
  a deliberate staff action.
- An optional time limit is **checked on the server** from when
  the attempt starts; a student's clock or browser cannot extend
  it. An attempt that passes its deadline is expired, not quietly
  accepted late.
- MCQ answers are auto-marked on submission. **Short and essay
  answers are never auto-marked**: the attempt stays awaiting
  teacher marking until a teacher records marks at
  `quizzes/<pk>/attempts/<id>/mark/`.
- Applying an attempt's score to a CA component is an **explicit,
  audited staff action** (`quizzes/<pk>/attempts/<id>/apply-component/`),
  never automatic on submission. A quiz score changes no report
  card until a staff member chooses to apply it.

## Result SMS text (generation only — nothing is sent)

- Staff page `sms-results/` (with `sms-results.csv`) generates a
  short per-student summary — name, term, average, position when
  it fits, and the report verification code — for the school to
  paste or upload into **its own** SMS provider.
- **EduAssess does not send SMS**, holds no provider credentials
  and stores no guardian phone numbers: the CSV's `phone` column
  is intentionally blank for the school to fill from its own
  records. Generating the file sends nothing to anyone.
- Segment maths is shown before the school pays for anything.
  GSM text holds 160 characters in one segment (153 per segment
  when concatenated; extension characters such as `€` and `[`
  cost double). Common symbols are transliterated first (`₦`
  becomes `NGN`, curly quotes/dashes become ASCII) to stay GSM.
  If a name still needs Unicode, the message holds only 70
  characters per segment (67 concatenated) and the row carries a
  warning saying so. Text is shortened to fit the segment limit
  (school name first, then position, then the student's name);
  the verification code is kept, and any truncation is warned
  about rather than silent.

## Honest limits

- No questions ship with the package and none are generated by
  AI; quality, syllabus fit and difficulty labels are entirely
  the school's judgement.
- Nothing here is exam-board material or a claim about any
  board's format, scale or standards.
- Auto-marking covers MCQ only. Short/essay marking, moderation
  and any decision to apply a quiz score to a CA component remain
  teacher/staff decisions.
- SMS is text generation only: delivery, cost, consent and phone
  numbers are the school's, through its own provider.
- Still synthetic data only, mock AI provider by default, no live
  school users or pilot yet.
