# Tests, Marks and Approval Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Staff record marks for paper tests in the LMS, an admin approves them, and students and staff see results and reports.

**Architecture:** Three new DocTypes with no role permissions beyond System Manager; all access goes through whitelisted methods in `lms/lms/exams.py`, which check `lms/lms/permissions.py`. Approval copies each result into `published_snapshot`; students only ever read that copy. The frontend adds a Tests list, a marks grid and printable reports.

**Tech Stack:** Frappe (Python 3.14), Vue 3 with frappe-ui, Vitest.

**Spec:** `docs/superpowers/specs/2026-12-29-cbse-tutor-design.md`

**Not in this plan:** the report card PDF. The owner's report card skill has not been provided. Task 5 produces the data it will be given (`report_card_data`); rendering, preview and download are a follow-up plan. Bot messages are build step 2.

## Global Constraints

- DocType names use `LMS Exam` (screen label "Tests"), so no code file is mistaken for a test module.
- Monthly sections, 25 marks each. Up to Class 8: English, Maths, Science, General Knowledge. Class 9–10: English, Maths, Science, Social Science. Class 11–12: Maths, Physics, Chemistry, Biology; PCM has no Biology, PCB no Maths.
- States: `Draft`, `Announced`, `Awaiting Approval`, `Published`. (`Announced` is only an option here; step 2 sets it.)
- Approve or return: role `Admin`, `Moderator`, or System Manager. Enter and submit: batch instructors, Moderator, `Admin`.
- Rank is never returned to students.
- Writes are `@frappe.whitelist(methods=["POST"])`; no `allow_guest`.
- User-visible text uses `__()` / `_()`. UI uses frappe-ui components.
- Conventional Commits; branch from `develop`.

**Running tests.** The dev container mounts `/home/pkumar02/frappe-lms`, not this worktree, so do the work on a branch in the checkout the container mounts. Start it as in the compose override, then:

```bash
docker exec -w /home/frappe/frappe-bench lms-frappe-1 bench --site lms.localhost set-config allow_tests true
docker exec -w /home/frappe/frappe-bench lms-frappe-1 bench --site lms.localhost migrate
docker exec -w /home/frappe/frappe-bench lms-frappe-1 bench --site lms.localhost run-tests --app lms --module <module>
```

`<module>` below is `lms.lms.doctype.lms_exam.test_lms_exam` unless stated. Frontend: `cd frontend && yarn vitest run src/tests/<file>`.

## Review Focus

1. A student joins or leaves the batch after marks were entered: a new student blocks submit until marked or absent; a departed student's saved result is ignored.
2. A score that is blank, negative, above the maximum or not a number: blank means "not entered"; the others are refused with the student and subject named.
3. A published mark is edited: the student keeps seeing the approved value until the next approval, including after a return.
4. Two teachers save different columns from grids loaded earlier: neither overwrites the other.
5. Sections are changed after marks exist: refused.

---

### Task 1: Class on a batch, and the section split

**Files:**
- Modify: `lms/lms/doctype/lms_batch/lms_batch.json` (add `class_level`, `stream`)
- Create: `lms/lms/doctype/lms_exam_split/` (`lms_exam_split.json`, `.py`, `__init__.py`)
- Create: `lms/lms/exam_split.py`, `lms/patches/v2_0/set_up_exam_split.py`
- Modify: `lms/patches.txt`, `lms/install.py` (`after_install`)
- Test: `lms/lms/test_exam_split.py` (module `lms.lms.test_exam_split`)

**Interfaces — Produces:**
- `LMS Batch.class_level`: Select, blank, `Under Class 5`, `Class 5` … `Class 12`. `LMS Batch.stream`: Select, blank, `PCM`, `PCB`.
- `LMS Exam Split` fields: `class_level`, `subject`, `max_marks` (Int). System Manager DocPerm only.
- `default_sections(batch: str) -> list[dict]` returning `[{"subject": str, "max_marks": int}]`
- `seed_exam_split() -> None` (create-if-absent), `class_from_title(title: str) -> tuple[str, str]`

- [ ] **Step 1: Write the failing tests**

```python
def test_class_from_title(self):
    self.assertEqual(class_from_title("Class 10 (2026-27) · Motipur"), ("Class 10", ""))
    self.assertEqual(class_from_title("Class 11 PCB (2026-27) · Muzaffarpur"), ("Class 11", "PCB"))
    self.assertEqual(class_from_title("Under Class 5 (2026-27) · Motipur"), ("Under Class 5", ""))
    self.assertEqual(class_from_title("Spoken English"), ("", ""))

def test_default_sections(self):
    # a batch per (class_level, stream); compare the subject lists in order
    self.assertEqual(subjects("Class 6"), ["English", "Maths", "Science", "General Knowledge"])
    self.assertEqual(subjects("Class 10"), ["English", "Maths", "Science", "Social Science"])
    self.assertEqual(subjects("Class 12", "PCM"), ["Maths", "Physics", "Chemistry"])
    self.assertEqual(subjects("Class 12", "PCB"), ["Physics", "Chemistry", "Biology"])
    self.assertEqual(subjects("Under Class 5"), ["English", "Maths", "General Knowledge"])
    self.assertEqual(subjects(""), [])
```

- [ ] **Step 2:** Run module `lms.lms.test_exam_split`. Expected: FAIL (import error).
- [ ] **Step 3:** Implement the fields, DocType and functions. The patch calls `seed_exam_split()` and backfills `class_level`/`stream` on batches where both are blank; `after_install` calls `seed_exam_split()`. Show the two fields on the frontend batch form (`frontend/src/pages/Batches/BatchForm.vue`).
- [ ] **Step 4:** `migrate`, then run the module. Expected: PASS.
- [ ] **Step 5:** Commit `feat(exams): class on a batch and monthly section split`.

### Task 2: The exam

**Files:**
- Create: `lms/lms/doctype/lms_exam/`, `lms/lms/doctype/lms_exam_section/` (child), `lms/lms/exams.py`
- Modify: `lms/lms/permissions.py`
- Test: `lms/lms/doctype/lms_exam/test_lms_exam.py`

**Interfaces:**
- Consumes: `default_sections`.
- Produces:
  - `LMS Exam`: `title`, `kind` (`Monthly`/`Other`), `batch` (Link), `exam_date` (Date), `syllabus` (Small Text), `sections` (child `subject`, `max_marks`), `status`, `return_note`, `approved_by`, `approved_on`. `track_changes`.
  - permissions: `can_approve_exam(user: str | None = None) -> bool`, `can_work_exam(batch: str, *, user: str | None = None) -> bool`
  - `create_exam(batch: str, title: str, kind: str, exam_date: str, syllabus: str = "", sections: list | None = None) -> str`
  - `list_exams(batch: str | None = None) -> list[dict]` (staff: only batches they can work)

- [ ] **Step 1: Write the failing tests.** Fixtures in `setUpClass`: instructor, admin (role `Admin`), moderator, two students, outsider, a Class 10 batch with both students enrolled; follow `lms/tests/security/test_batch_announcements.py`.

```python
def test_monthly_exam_takes_the_class_sections(self):
    name = as_user(self.instructor, create_exam, self.batch, "Jan", "Monthly", "2027-01-10")
    doc = frappe.get_doc("LMS Exam", name)
    self.assertEqual([s.max_marks for s in doc.sections], [25, 25, 25, 25])
    self.assertEqual(doc.status, "Draft")

def test_only_staff_create_and_list(self):
    for user in (self.student, self.outsider):
        with self.assertRaises(frappe.PermissionError):
            as_user(user, create_exam, self.batch, "Jan", "Monthly", "2027-01-10")
        with self.assertRaises(frappe.PermissionError):
            as_user(user, list_exams, self.batch)

def test_no_sections_is_refused(self):
    with self.assertRaises(frappe.ValidationError):
        as_user(self.instructor, create_exam, self.batch, "Unit", "Other", "2027-01-10")
```

- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. The controller refuses empty sections, repeated subjects, `max_marks < 1`, and any change of `status` to `Published` unless `self.flags.approving` is set.
- [ ] **Step 4:** `migrate`, run. Expected: PASS.
- [ ] **Step 5:** Commit `feat(exams): create paper tests for a batch`.

### Task 3: Entering marks

**Files:**
- Create: `lms/lms/doctype/lms_exam_result/`, `lms/lms/doctype/lms_exam_mark/` (child)
- Modify: `lms/lms/exams.py`
- Test: same module

**Interfaces — Produces:**
- `LMS Exam Result`: `exam`, `member` (Link User), `member_name`, `absent` (Check), `marks` (child: `subject`, `state` Select `Pending`/`Scored`/`Not Taken`, `score` Float), `published_snapshot` (Long Text, JSON), `published_on`. Unique per exam and member. `track_changes`.
- `get_marks_sheet(exam: str) -> dict`: `{exam, title, status, return_note, can_edit, can_approve, sections, rows: [{member, member_name, absent, marks: {subject: {state, score}}}], missing: int}`; one row per student enrolled now.
- `save_marks(exam: str, cells: list[dict]) -> dict`, cell `{"member", "subject", "value"}` or `{"member", "absent": bool}`; `value` is `""`, `"NT"` or a number as text. Returns the sheet.

- [ ] **Step 1: Write the failing tests**

```python
def test_blank_is_not_zero(self):
    sheet = save(self.instructor, [cell(self.s1, "Maths", "0"), cell(self.s1, "English", "")])
    row = row_of(sheet, self.s1)
    self.assertEqual(row["marks"]["Maths"], {"state": "Scored", "score": 0})
    self.assertEqual(row["marks"]["English"]["state"], "Pending")

def test_bad_scores_are_refused(self):
    for bad in ("-1", "26", "abc", "nan", "inf"):
        with self.assertRaises(frappe.ValidationError):
            save(self.instructor, [cell(self.s1, "Maths", bad)])

def test_two_saves_keep_both_columns(self):
    save(self.instructor, [cell(self.s1, "Maths", "20")])
    sheet = save(self.moderator, [cell(self.s1, "English", "18")])
    self.assertEqual(row_of(sheet, self.s1)["marks"]["Maths"]["score"], 20)

def test_students_cannot_read_or_write_the_sheet(self): ...  # PermissionError for get_marks_sheet and save_marks
def test_member_outside_batch_is_refused(self): ...          # ValidationError
def test_sections_frozen_once_marks_exist(self): ...         # edit doc.sections -> ValidationError
```

- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. Only the cells sent are written. Lock the result row (`for_update=True`) before changing it. `save_marks` refuses when status is `Awaiting Approval`; on a `Published` exam it sets the status back to `Draft`.
- [ ] **Step 4:** Run. Expected: PASS.
- [ ] **Step 5:** Commit `feat(exams): enter section marks`.

### Task 4: Submit, approve, return

**Files:** Modify `lms/lms/exams.py`; test same module.

**Interfaces — Produces:**
- `submit_exam(exam: str) -> None`, `approve_exam(exam: str) -> None`, `return_exam(exam: str, note: str) -> None`
- Snapshot JSON: `{"sections": [{"subject", "max_marks", "state", "score"}], "absent": bool, "total": float | None, "out_of": int, "percentage": float | None, "rank": int | None, "change": float | None}`

- [ ] **Step 1: Write the failing tests**

```python
def test_submit_needs_every_cell(self):
    with self.assertRaises(frappe.ValidationError): as_user(self.instructor, submit_exam, self.exam)

def test_teacher_cannot_approve(self):
    fill_all(); as_user(self.instructor, submit_exam, self.exam)
    with self.assertRaises(frappe.PermissionError): as_user(self.instructor, approve_exam, self.exam)

def test_approval_publishes_totals_rank_and_change(self):
    # s1 20+20+20+20, s2 10+10+10+10
    self.assertEqual(snap(self.s1)["total"], 80)
    self.assertEqual(snap(self.s1)["percentage"], 80.0)
    self.assertEqual((snap(self.s1)["rank"], snap(self.s2)["rank"]), (1, 2))
    # a second monthly exam where s1 scores 90%
    self.assertEqual(snap(self.s1, second)["change"], 10.0)

def test_not_taken_and_absent(self):
    # NT section leaves out_of 75; absent gives total None and rank None

def test_correction_keeps_old_value_until_reapproved(self):
    publish(); save(self.instructor, [cell(self.s1, "Maths", "25")])
    self.assertEqual(maths_score(snap(self.s1)), 20)
    as_user(self.instructor, submit_exam, self.exam)
    as_user(self.admin, return_exam, self.exam, "check")
    self.assertEqual(maths_score(snap(self.s1)), 20)

def test_new_student_blocks_submit(self): ...   # enroll a third student -> ValidationError naming them
def test_departed_student_is_ignored(self): ... # s2 un-enrolled with marks missing: submit succeeds, s2 gets no snapshot
```

- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. Submit only from `Draft`/`Announced`; approve and return only from `Awaiting Approval`; return sets `Draft` and `return_note`. Lock the exam row for each transition. `percentage` is rounded to 2 places; rank is by percentage, ties share a rank; `change` compares with the previous published `Monthly` exam of the same batch by `exam_date`.
- [ ] **Step 4:** Run. Expected: PASS.
- [ ] **Step 5:** Commit `feat(exams): admin approval publishes results`.

### Task 5: Results and report data

**Files:** Modify `lms/lms/exams.py`; test same module.

**Interfaces — Produces:**
- `my_results() -> list[dict]`: `{exam, title, kind, exam_date}` plus the snapshot without `rank`
- `mark_list(exam: str) -> dict` (staff): `{title, batch_title, exam_date, sections, rows}` from snapshots, with rank
- `progress_report(member: str, batch: str) -> dict`: `{member_name, batch_title, results: [...]}`; staff of the batch (with rank), or the member themself (without)
- `report_card_data(exam: str, member: str) -> dict` (not whitelisted): `{student_name, batch_title, exam_title, exam_date, sections, total, out_of, percentage, change, weakest_subject, history: [{title, exam_date, percentage}]}`; current marks for this exam, approved snapshots for history (last 6, `Monthly`)

- [ ] **Step 1: Write the failing tests**

```python
def test_student_sees_only_own_approved_results_without_rank(self):
    self.assertEqual(as_user(self.s1, my_results), [])        # before approval
    publish()
    [result] = as_user(self.s1, my_results)
    self.assertNotIn("rank", result)
    with self.assertRaises(frappe.PermissionError): as_user(self.s1, progress_report, self.s2, self.batch)
    with self.assertRaises(frappe.PermissionError): as_user(self.s1, mark_list, self.exam)

def test_report_card_data_holds_one_student(self):
    data = report_card_data(self.exam, self.s1)
    self.assertEqual(data["weakest_subject"], "Science")   # the lowest score / max
    self.assertNotIn("rank", data)
    self.assertNotIn(self.s2, frappe.as_json(data))
```

- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run, then `run-tests --app lms --module lms.tests.test_guest_surface` and `lms.tests.test_docperm_snapshot`. Expected: PASS apart from failures already on `develop`.
- [ ] **Step 5:** Commit `feat(exams): student results and report data`.

### Task 6: Tests list and create form

**Files:**
- Create: `frontend/src/pages/Exams/Exams.vue`, `frontend/src/pages/Exams/NewExamForm.vue`
- Modify: `frontend/src/routes.js`, `frontend/src/utils/index.js` (sidebar, near `Batches`), `frontend/src/utils/mobileNav.ts`
- Test: `frontend/src/tests/Exams.test.ts`

**Interfaces — Produces:** routes `Exams` `/tests` (child `NewExam` `new`, via `useFormRoute`). Staff see `list_exams` with status and a "New test" button; students see `my_results` with section marks, total, percentage and change.

- [ ] **Step 1:** Write `Exams.test.ts` in the style of `ravenSettings.test.ts` (only `createResource` and `toast` replaced): `shows my results without a rank column to a student`, `shows New test to staff`, `monthly kind sends no sections; other kind sends the typed sections`.
- [ ] **Step 2:** `yarn vitest run src/tests/Exams.test.ts`. Expected: FAIL.
- [ ] **Step 3:** Implement. Staff is decided by the server: `list_exams` raising a permission error means the student view.
- [ ] **Step 4:** Run. Expected: PASS.
- [ ] **Step 5:** Commit `feat(exams): tests list and create form`.

### Task 7: Marks grid

**Files:** Create `frontend/src/pages/Exams/ExamMarks.vue`; modify `routes.js`; test `frontend/src/tests/ExamMarks.test.ts`.

**Interfaces — Consumes:** `get_marks_sheet`, `save_marks`, `submit_exam`, `approve_exam`, `return_exam`. **Produces:** route `ExamMarks` `/tests/:examName`.

- [ ] **Step 1:** Tests: `save sends only changed cells`, `submit is disabled while cells are missing or unsaved`, `approve and return show only when can_approve and status is Awaiting Approval`, `inputs are read-only while awaiting approval`, `a server refusal keeps what was typed`.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement: students by section grid, `AB` through the Absent checkbox, `NT` typed in a cell, "Return" asks for a note, the note shows on a returned test, leaving with unsaved cells warns. Each input has an accessible label naming student and subject.
- [ ] **Step 4:** Run. Expected: PASS.
- [ ] **Step 5:** Commit `feat(exams): marks grid with submit and approval`.

### Task 8: Printable reports

**Files:** Create `frontend/src/pages/Exams/MarkList.vue`, `ProgressReport.vue`; modify `routes.js`, `ExamMarks.vue`, `Exams.vue` (links); test `frontend/src/tests/ExamReports.test.ts`.

**Interfaces — Produces:** routes `/tests/:examName/print`, `/tests/progress/:batchName/:member`.

- [ ] **Step 1:** Tests: `mark list shows AB and NT`, `progress report omits rank when the data has none`.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement with a Print button calling `window.print()` and print CSS hiding navigation.
- [ ] **Step 4:** Run `yarn test`, then `yarn build`. Expected: both succeed.
- [ ] **Step 5:** Check by hand on `lms.localhost:8000/lms/tests` as teacher, admin and student: enter, submit, approve, view, correct, print.
- [ ] **Step 6:** Commit `feat(exams): printable mark list and progress report`.
