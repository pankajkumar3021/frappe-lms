# @CBSETutor — Design

Date: 2026-12-29
Status: draft, awaiting approval
Related: `2026-12-29-question-bank-import-design.md` (needed only for quiz drills)

## Intent

First, the bot manages assignments, monthly tests and other exams. Second, it
clears doubts and helps students with assignments. Tests are written on paper at
the centre; staff evaluate them and enter marks in the LMS. Students use Raven,
or the LMS on the web if they prefer.

## Goals

- Staff create a test, announce it, enter section marks and publish, in the LMS.
- The bot announces tests, reminds, chases missing marks and sends each student
  their own result.
- Teachers have the bot post assignments to batch channels; it tracks
  submissions, reminds, and reports to the teacher.
- Doubt and assignment help in a private chat, and in channels when mentioned.

## Non-goals (v1)

- Grading answer sheets or assignments.
- Writing tests, quizzes or assignments.
- Photos of handwritten work.
- Importing past marks from the tracker; messaging parents.
- Unapproved daily nudges (original FR-4).

## Anti-goals

- A student sees another student's marks or records.
- Marks appear in a channel.
- Marks reach a student before staff publish them.

## Note: answer sheet evaluation is a separate agent

Evaluating handwritten answer sheets is not part of @CBSETutor (owner,
2026-12-29). If built, it is a separate agent. The tutor takes marks only from
the LMS marks screen, whoever or whatever suggested them. See
`2026-12-29-answer-sheet-evaluation-pilot-design.md`.

## Monthly test (from the live tracker, Setup tab)

One 2-hour paper, 25 marks per section, out of 100.

| Classes | Sections |
|---|---|
| Up to 8 | English, Maths, Science, General Knowledge |
| 9–10 | English, Maths, Science, Social Science |
| 11–12 | Maths, Physics, Chemistry, Biology (only those the student takes) |

Classes 5 and 6 have no Social Science (owner, 2026-12-29). The first test month
in the tracker is January 2027.

Other exams, such as the Class 10 twice-weekly series, use the same records with
their own sections.

## Approaches

| | What | Trade-off |
|---|---|---|
| A | Tutor mode inside Disha | Least work; office and study chat mixed |
| **B** | Separate `@CBSETutor` bot, code in `gradex_agent` | Own identity, reuses safety and limits; isolation rests on code and tests |
| C | Separate FastAPI service (original spec) | Strongest isolation; duplicates safety, limits and message handling |

**B is the author's recommendation; approving this document confirms it.**

Marks: kept in the LMS (owner's choice). The tracker stays for old marks and is
not written to.

## Design

### Tests (this repo, `lms`)

- **Test:** title, kind (monthly or other), batch, date, syllabus, sections
  (subject, maximum), state (draft, announced, awaiting approval, published). Monthly sections are
  filled from a configurable split by class; a PCM batch has no Biology, a PCB
  batch no Maths.
- **Test Result:** one per student per test: marks per section, absent, or
  section not taken. A blank section means "not entered" and blocks publishing.
- **Marks screen:** grid of students by section. Batch instructors and
  Moderators can edit; each change records who made it. The LMS has no
  subject-per-teacher record, so column ownership is not enforced.
- **Calculated:** total, percentage, rank in batch, change from last monthly
  test. Rank is not sent to students.
- **Approval:** when every mark is in, a teacher submits the test. An Admin (or a
  Moderator) reviews the mark list, then approves and publishes, or returns it
  with a note. Until then students see nothing, in the LMS or from the bot. A
  correction to published marks needs the same approval before the student sees
  it.
- **Reports:** printable class mark list and student progress report. Students
  see their own published results in the LMS.

### What the bot does (`gradex_agent`)

| Event | Action | Approval |
|---|---|---|
| An admin releases a test paper after the test | Posts it to the batch channel and opens its thread | The release |
| Staff press Announce on a test | Posts date and syllabus to the batch channel; reminds the day before | The button |
| After test date, marks missing | Private message to the batch's teachers | None, staff only |
| A teacher submits a test | Private message to admins that it awaits approval | None, staff only |
| An admin approves | Private result and report card PDF to each student, with an offer of help | The admin's approval |
| Teacher asks to post an assignment | Preview, then posts with optional due date; adds it to the batch assessments if missing | "yes" from that teacher within 30 minutes |
| Due date near or passed | One private reminder to those without a submission; summary to the teacher | Given when posting |

"What is pending?" lists upcoming tests and unsubmitted assignments. Due dates
are kept by the bot, since `LMS Assignment` has none. A student with no Raven
account sees results in the LMS only; staff get a list.

### Report cards

A PDF with graphs and analysis for each student, made with a skill the owner
will provide, and sent privately by the tutor.

- **When:** generated after a teacher submits the test. The admin previews the
  cards with the mark list; approving releases both. Students get exactly the
  file the admin could preview. A correction regenerates the card and needs
  approval again.
- **How it runs (to confirm once the skill is seen):** layout, graphs and figures
  are produced by code from the LMS records; Claude writes only the analysis
  text. Running the whole skill as an agent for each student is the alternative:
  more flexible, but it varies between students, costs more and needs a place
  that can execute its scripts.
- **Privacy:** only that student's figures go to the model. The file is private
  and sent only in their own chat (as Disha's `dm_file` does).
- **PDF:** the production image has no PDF renderer (as recorded at deploy);
  add the one the skill needs.
- A student with no Raven account can download it in the LMS.

### Discussion threads

Each assignment post and each test paper gets one thread in the batch channel.

| | Assignment | Test paper |
|---|---|---|
| Opens | With the post | Only after the test, when an admin releases the paper |
| Tutor gives | Hints only until the due date | Worked solutions from the paper and marking scheme |

- There is no thread before a test; syllabus questions go to the private chat.
- Release is separate from approving results. Where branches sit the same paper
  on different days, an admin releases it after the later one.
- The tutor answers in a thread when mentioned; teachers answer too. The batch's
  teachers are mentioned on the thread so they are notified.
- Marks are never discussed in a thread. A recheck request goes privately to the
  teacher.
- Staff attach the paper and marking scheme to the test. Without them the tutor
  says it cannot answer paper questions.
- Assignment and test threads, with their posts, are excluded from the 30-day
  deletion until the session ends (change in `lms/lms/raven_retention.py`).
- Students must join a thread to reply (Raven behaviour, from its develop
  source). A bot creating and posting in a thread is unconfirmed: try it on the
  dev site, on the pinned Raven version, before building on it.

### Doubts and assignment help

Hint first; no complete answer to an assignment the student has not submitted.
Flags CBSE step-marking pitfalls, short messages, cites the NCERT chapter and
never invents one. Claude through `gradex_agent.llm`. Passages are filtered by
class and subject with SQLite full-text search; change if recall is poor. During
an open graded quiz it declines quiz help (a deterrent, not a guarantee). Drills
come later and need the question import.

### Routing, access and safety

Private chats with the tutor and channel mentions are handled; Disha's handler
skips them and the tutor runs Disha's safety check first. The sender is the
session user. Records are read in-process for that user and checked through
`lms/lms/permissions.py`; the model gets no tool that accepts a student ID.
Channel replies go in a thread and carry no personal data. The tutor joins class
channels automatically. 40 replies per student per day. Other messages older than
30 days are deleted from channels (existing retention).

### LMS web

A side panel showing the same private chat, aware of the open lesson or
assignment. The LMS must work without `gradex_agent`.

## Testing

No paper or thread before release; assignment and test threads survive
the 30-day clean-up. Approval gate (teachers cannot publish; unapproved marks are unreadable by
students), blank-versus-absent, per-class sections and totals, another
student's marks unreachable, channel messages carry no marks, post needs the
right person and a "yes", reminders sent once, safety verdict stops the tutor,
daily limit. A report card holds only its own student's data and is
unreadable before approval. Model calls are stubbed.

## Build order

1. Tests, marks screen, admin approval, reports, report cards (download).
2. Bot: announcements, results, missing-marks and pending.
3. Assignments, and assignment and test-paper threads.
4. Doubts and assignment help.
5. LMS side panel, then quiz drills.

Until step 1 is live, monthly marks stay in the tracker.

## Needed from the owner

- The report card skill, before step 1 is planned in full.

- Batches with students and teachers correct in the LMS.
- NCERT and marking-scheme PDFs for step 4.

## Left to the builder

DocType names and layout, screen components, prompts, chunking.
