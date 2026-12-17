# Guardian portal, report releases, announcements & comment quality (v1.4.0)

v1.4.0 is an additive minor release: the frozen v1.0.0 surface and
the 1.1.0–1.3.0 additions are unchanged. It adds a guardian portal
with staff-linked accounts, report-release scheduling, school
announcements, and a staff comment-quality analytics page. The
existing signed guardian report links keep working exactly as
before — see [guardian-access.md](guardian-access.md).

Honest status, unchanged: synthetic data only, the labelled mock AI
provider is the default, there are **no live school users and no
pilot yet**, and no real-provider AI evaluation has been run. The
features below are built and tested against synthetic data; they
are not production-validated.

## Guardian portal accounts

The portal gives a guardian a signed-in home for the report(s) of
the student(s) linked to them, instead of (or alongside) a one-off
signed link per report.

- **Staff-linked, no self-signup.** There is no public registration
  page, and EduAssess never creates user accounts. Staff link an
  *existing* host-project account to one or more students (a
  guardian profile); only staff can add or remove a link. A
  guardian who was never linked sees no students, and a profile
  grants no staff access — non-staff guardians are refused by the
  staff pages exactly like any other non-staff user.
- **The host provides login.** Accounts are ordinary host-project
  user accounts: sign-in, passwords, password reset, and any
  two-factor or single-sign-on policy belong to the host Django
  project, not to EduAssess. EduAssess stores only the
  account-to-student link, never a password.
- **Isolation.** A guardian account can see only its own linked
  students. Another student's report is indistinguishable from a
  report that does not exist (the same generic not-found response
  as the signed-link flow), so the portal cannot be used to probe
  which students or reports exist. Removing a link revokes that
  student's visibility immediately; the account itself is the
  host's to disable or delete.
- **Same teacher gate.** The portal shows only teacher-approved
  comments, exactly like signed links: pending or rejected comment
  text is never shown to guardians, and release scheduling (below)
  applies on top of that gate.
- **Signed links still work.** Portal accounts complement the
  expiring bearer links in [guardian-access.md](guardian-access.md);
  neither replaces the other, and a school can use either or both.

## Report-release scheduling

Staff can control *when* one class's reports for a term/session
become visible to guardians (portal and signed links alike), for
example to hold reports until a parents' meeting or a fixed
release morning. Each class/term/session has its own release
setting.

- **No release row means released.** If staff have never created a
  release setting for a class/term/session, results are visible as
  they always were. Upgrading to v1.4.0 therefore hides nothing:
  scheduling is opt-in per class and period, and only what staff
  explicitly schedule is held back.
- **Scheduled (future) release.** While the release time is in the
  future, guardians cannot see that period's reports yet — they get
  the same generic not-yet-available response as for a report with
  no approved comment, with no scores, comments or hints leaked.
  Staff always see results normally; scheduling gates guardian
  visibility only, never staff work.
- **Released.** From the release time onward, linked guardians and
  valid signed links can view the approved report as usual.
- **Unrelease.** Staff can withdraw a release at any time by
  clearing its release time: the row stays, explicitly unreleased,
  until staff release it again. (Deleting the row instead would
  revert to released-by-default, so unreleasing is never a
  deletion.) Guardian visibility stops again; nothing else is
  deleted — scores, comments, links and portal accounts are
  untouched, and re-releasing restores visibility. Unreleasing
  cannot un-show a report a guardian already viewed or downloaded;
  it only stops further access.
- Release changes are staff actions and are written to the audit
  trail like other staff decisions.
- The same gate applies to the portal transcript and attendance
  views per period: unreleased periods are omitted (the portal
  transcript average is recomputed over shown terms only), while
  the signed-link flow keeps its generic not-found response.
  The portal report is HTML; signed links keep their PDF.

## Announcements

Staff can publish school announcements to guardians in the portal
(for example term dates, fee reminders or meeting notices).

- **Audience.** Each announcement is targeted by staff at one of
  three audiences: everyone, all guardians, or the guardians of
  one class. A guardian sees only announcements whose audience
  includes them; another class's announcements are not visible to
  them. Staff see every current announcement on the dashboard,
  whatever its audience.
- **Visibility window.** An announcement is *current* from its
  publish time (inclusive) until its expiry (exclusive; blank
  expiry means it does not expire). Before publishing and after
  expiry it is hidden from guardians, so expired notices do not
  pile up in the portal.
- **Notifications are recorded-only.** Publishing records one
  row in the existing notification outbox (channel/status
  `announcement`/`recorded`) per publication — edits that stay
  published do not duplicate it, and unpublishing then
  republishing records a fresh row. But — as everywhere in
  EduAssess — **nothing is ever sent by this app**: there is no
  email/SMS/WhatsApp sending integration. A scheduled
  announcement displays automatically when due; with no scheduler
  in the app, its outbox row is recorded lazily on the next
  portal/dashboard/announcements view. Do not tell guardians an
  announcement was "sent" unless your own sender actually sent it.
- Announcements are school notices, not report data: keep scores
  and grades out of announcement text, just as the report-ready
  outbox messages contain no scores.

## Comment-quality analytics

The staff-only `comment-analytics/` page summarises how teachers
decided on drafted report comments, overall and split by draft
source (AI vs template), with optional term/session filters (blank
means all). The maths lives in the zero-dependency core
(`eduassess.comment_analytics`: `edit_similarity`,
`summarise_comment_quality`), so it can be reused and tested
without Django. No student names are read or shown — aggregates
only.

Definitions, exactly as computed:

- **Decided** = approved as-is + edited-then-approved + rejected.
  Pending comments are counted separately and are *not* in any
  rate denominator.
- **Approval / edit / reject rates** are each count ÷ decided,
  shown as a percentage with the counts, e.g. `62.5% (5/8)`. When
  nothing has been decided the rate is "no data", never 0%.
- **Median edit similarity** compares each kept comment's draft
  with the final approved text (approved + edited records with a
  non-empty final text; that count is the `n=` shown).
  Similarity is the `difflib.SequenceMatcher` ratio after
  whitespace normalisation (strip + collapse whitespace runs; case
  and punctuation still count): 1.00 = unchanged, 0.00 = nothing in
  common. Both texts empty scores 1.0; exactly one empty scores
  0.0.
- **Small sample**: a row with fewer than 10 decided comments is
  labelled small sample. One decision swings its rates by more
  than ten points; treat such rows as anecdotes, not trends.
- **Source split**: a draft counts as template only when its stored
  provider is `template`. Every other provider — **including the
  labelled mock provider** used in demos and tests — counts under
  AI. Demo/mock numbers therefore say nothing about a real AI
  provider. (In the core API, an unrecognised source is bucketed
  as `other`, never silently as AI or template.)
- **What it does not measure**: similarity and edit rates measure
  how much teachers changed the text, **not AI quality**. Heavy
  editing may mean weak drafts, strict teachers, a house style the
  drafts do not match, or a small sample. Use the page to decide
  where to look closer, not as a verdict on a provider, a template
  set, or a teacher.

## Backup sections

Backups gain additive sections for the v1.4.0 data
(`guardian_profiles` by username + student ids, `report_releases`,
`announcements`), following the existing rules:

- Older backups without the new sections still restore; restoring
  one leaves v1.4.0 data as it is rather than failing.
- Secrets stay out: backups never contain passwords, guardian-link
  token hashes, API keys or notification recipients. Host user
  accounts are not part of a backup, so after restoring into a
  fresh database, guardian links may need re-linking to accounts
  the host recreates — the backup cannot recreate logins.
- Release settings and announcements restore as data only; a
  restored future release time still gates visibility, and
  restored announcements still obey their audience and window.

## Honest limitations

- **Host provides login.** EduAssess ships no sign-up, password
  reset, or identity proofing for guardians. Verifying that an
  account really belongs to a student's guardian before linking it
  is the school's responsibility — a wrong link shows that
  student's approved reports to the wrong person.
- **Notifications are never sent.** Announcement and report-ready
  notifications are recorded in the outbox only. Any actual
  email/SMS/WhatsApp delivery is the host school's own system.
- **No real users or pilot.** Everything above is tested with
  synthetic data only. There are no live school users, no pilot,
  and no real-provider AI evaluation yet (issue #4); the comment
  analytics over mock drafts demonstrate the arithmetic, not AI
  quality.
- **Unrelease is not recall.** Withdrawing a release stops further
  guardian access; it cannot retrieve reports already viewed,
  printed or downloaded.
- The portal is a viewing surface for approved reports and
  announcements. It is not a messaging system, a payments system,
  or a parent–teacher chat, and it does not let guardians edit any
  school data.
