# Question Bank Import — Design

Date: 2026-12-29
Status: draft, awaiting approval

## Scope split

The CBSE Tutor Bot spec covers several independent projects, built one at a time:

1. **Question bank import (this document).**
2. **Tutor API.** Student-scoped whitelisted endpoints in `lms/lms/api.py` or a
   module beside it (`get_student_pending_work`, `get_chapter_material`).
3. **Tutor service.** FastAPI + PydanticAI, Raven webhooks, NCERT ingestion,
   nudges. Lives outside this repo.

Changes to the original spec so far: handwritten-photo doubts are removed for
now. Quiz and assignment creation is deferred until the owner asks for it.

## Intent

Questions are authored outside LMS, in
`~/projects/gradex-content/cbse/question-bank/question-bank.db`. The owner keeps
adding classes and subjects. LMS must be able to take that content in
repeatedly, with no code change for a new class or subject.

## Goals

- A re-runnable, one-way sync from the bank into `LMS Question`.
- New classes, subjects and chapters are picked up from the data itself.
- Re-running updates changed questions in place and never duplicates them.
- Images in the bank become Frappe Files used by the question.

## Non-goals

- Creating `LMS Quiz` or `LMS Assignment` records.
- Editing the bank from LMS. Where both changed, the bank wins.
- Student-facing UI.

## What the bank contains (checked 2026-12-29)

- Tables: `questions`, `answers`, `images`, `question_images`, `question_tags`.
- 8,592 questions. 5,360 have no answer row, 676 have an answer marked
  `missing`, 2,556 have one marked `complete`.
- **`complete` does not mean answered.** Some `complete` answers only say
  "Answer pending: to be transcribed" (374 in Class 12).
- Question `status` is one of `draft`, `needs_review`, `reverified`,
  `text-curated`, `verified`. Their exact meanings are not confirmed.
- `difficulty` mixes difficulty and question type (`medium`, `MCQ`,
  `SHORT ANSWER`), so it cannot be used to detect the type.
- MCQ options appear in at least two layouts: `(a) ...` on separate lines, and
  inline `A. ... B. ...`.
- Bodies are Markdown with HTML anchors, tag lines, `[marks]`, links to source
  answer files, and relative image references.

Questions with a real answer:

| Class 10 | | Class 12 | |
|---|---|---|---|
| Social Science | 790 (none verified) | Physics | 213 |
| Mathematics | 44 (none verified) | Chemistry | 187 |
| Science | 39 (all verified) | Mathematics | 162 |
| English | 39 (none verified) | Biology | 99 |

## Approaches

**A. Data-driven sync (recommended).** One bench command imports every
class and subject it finds, filtered only by quality rules (status, has a real
answer). Nothing to configure when a class is added.

**B. Mapping DocType, one row per class and subject.** Gives per-subject
control, but is setup work for every new class, and there is nothing to map to
until quizzes are built. Can be added later if control is needed.

**C. Tutor service reads SQLite directly.** No import, but the file must live on
the server and nothing is graded in LMS. Rejected.

## Design (A)

**New fields on `LMS Question`** (DocType JSON, applied by `bench migrate`;
existing questions leave them empty):

- `bank_id` (unique): the bank's question ID, the join key.
- `bank_class`, `bank_subject`, `bank_chapter` (indexed): `LMS Question` has no
  course or chapter link today, so this is how later projects find questions.
- `bank_hash`: hash of everything imported, so unchanged rows are skipped.
- `bank_answer` (Text Editor): the model answer for non-MCQ questions, which
  `LMS Question` has nowhere to store.

**Command** — `lms/lms/question_bank.py`:

```
bench --site <site> execute lms.lms.question_bank.sync --kwargs "{'db_path': '/path/question-bank.db'}"
```

Optional arguments: `statuses` (default `verified,reverified`), `classes`,
`subjects`, `dry_run`.

1. Select questions with a selected status and a real answer (`complete` and
   not a pending placeholder).
2. Clean the body: drop anchors, headings, tag lines, source links and trailing
   text belonging to the next section. Convert to HTML, keeping maths intact.
3. If two or more options parse and the answer identifies the correct one,
   import as `Choices`. Otherwise import as `Open Ended` with the answer in
   `bank_answer`, and report it.
4. Store each referenced image once (by the bank's `sha256`) as a File and
   point the question and answer at it.
5. Create or update by `bank_id`; skip if `bank_hash` is unchanged.
6. A question imported earlier that no longer qualifies is **reported, not
   deleted**.

The summary lists created, updated, unchanged, unparsed and no-longer-qualifying
counts per class and subject. One bad question is reported and does not stop
the run.

**Running it.** The command runs where the site is, so the bank file is copied
to the server for a sync and removed afterwards.

**Access.** No new endpoint. `bank_answer` must never reach a student; a test
checks that the existing quiz and question reads do not return it.

## Testing

`lms/lms/test_question_bank.py`, against a small fixture SQLite bank: both MCQ
layouts, open-ended, image-bearing, pending placeholder, excluded status,
second run changes nothing, one changed row gives one update, a new class in
the fixture imports with no code change, `dry_run` writes nothing.

Before the first real run: a `dry_run` over the live bank, and the owner spot
checks a few imported questions per subject on the dev site.

## Calls made by the author

- Default statuses `verified,reverified`; `text-curated` (437 Class 10 Science
  rows), `needs_review` and `draft` are excluded until the owner says otherwise.
- Only answered questions are imported.
- Images are included.

## Left to the builder

Parser structure, Markdown library choice, hash inputs, batch and commit size.
