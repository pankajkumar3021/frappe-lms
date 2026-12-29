"""Paper tests: staff create them and enter marks, an admin approves, students read.

The LMS Exam doctypes grant nothing to LMS roles, so these methods are the only way in
and each one checks who is calling.
"""

import math

import frappe
from frappe import _

from lms.lms.exam_split import default_sections
from lms.lms.permissions import can_approve_exam, can_work_exam

LIST_FIELDS = ["name", "title", "kind", "batch", "exam_date", "status"]


def _require_work(batch: str):
	if not can_work_exam(batch):
		frappe.throw(_("You are not allowed to work on tests of this batch."), frappe.PermissionError)


@frappe.whitelist(methods=["POST"])
def create_exam(
	batch: str,
	title: str,
	kind: str,
	exam_date: str,
	syllabus: str = "",
	sections: list | str | None = None,
) -> str:
	_require_work(batch)
	sections = frappe.parse_json(sections) if isinstance(sections, str) else sections
	if not sections and kind == "Monthly":
		sections = default_sections(batch)
		if not sections:
			frappe.throw(_("Set the class (and stream) on this batch first, to get its subject sections."))
	exam = frappe.get_doc(
		{
			"doctype": "LMS Exam",
			"batch": batch,
			"title": title,
			"kind": kind,
			"exam_date": exam_date,
			"syllabus": syllabus,
			"sections": [
				{"subject": s.get("subject"), "max_marks": s.get("max_marks")} for s in sections or []
			],
		}
	)
	exam.insert(ignore_permissions=True)
	return exam.name


def _taught_batches() -> list[str] | None:
	"""The batches the caller works on, None meaning all. Anyone who works on none is refused."""
	if can_approve_exam():
		return None
	taught = frappe.get_all(
		"Course Instructor",
		{"parenttype": "LMS Batch", "instructor": frappe.session.user},
		pluck="parent",
	)
	if not taught:
		frappe.throw(_("You do not work on any tests."), frappe.PermissionError)
	return taught


@frappe.whitelist()
def exam_batches() -> list[dict]:
	"""The batches the caller may create a test for."""
	taught = _taught_batches()
	filters = {} if taught is None else {"name": ("in", taught)}
	return frappe.get_all("LMS Batch", filters, ["name", "title"], order_by="title asc")


@frappe.whitelist()
def list_exams(batch: str | None = None) -> list[dict]:
	"""The tests the caller works on."""
	filters = {}
	if batch:
		_require_work(batch)
		filters["batch"] = batch
	else:
		taught = _taught_batches()
		if taught is not None:
			filters["batch"] = ("in", taught)
	exams = frappe.get_all("LMS Exam", filters, LIST_FIELDS, order_by="exam_date desc, creation desc")
	titles = dict(
		frappe.get_all(
			"LMS Batch", {"name": ("in", [e.batch for e in exams])}, ["name", "title"], as_list=True
		)
	)
	for exam in exams:
		exam.batch_title = titles.get(exam.batch)
	return exams


def _enrolled(batch: str) -> list[dict]:
	members = frappe.get_all("LMS Batch Enrollment", {"batch": batch}, pluck="member")
	return frappe.get_all(
		"User", {"name": ("in", members)}, ["name", "full_name"], order_by="full_name asc, name asc"
	)


def _results(exam: str) -> dict:
	"""The saved result documents of an exam, by student."""
	names = frappe.get_all("LMS Exam Result", {"exam": exam}, pluck="name")
	docs = [frappe.get_doc("LMS Exam Result", name) for name in names]
	return {doc.member: doc for doc in docs}


def _result_of(exam: str, member: str) -> str | None:
	return frappe.db.get_value("LMS Exam Result", {"exam": exam, "member": member}, "name")


def _cells(exam, result) -> dict:
	"""Every section of the exam for one student, Pending where nothing was entered."""
	saved = {mark.subject: mark for mark in result.marks} if result else {}
	cells = {}
	for section in exam.sections:
		mark = saved.get(section.subject)
		state = mark.state if mark else "Pending"
		cells[section.subject] = {"state": state, "score": mark.score if state == "Scored" else None}
	return cells


def _can_edit_details(exam) -> bool:
	"""Once submitted, the title and date are what an admin approves and students see."""
	return exam.status in ("Draft", "Announced") and not _was_published(exam.name) or can_approve_exam()


def _was_published(exam: str) -> bool:
	return bool(frappe.db.exists("LMS Exam Result", {"exam": exam, "published_on": ("is", "set")}))


def _has_marks(results: dict) -> bool:
	"""Whether anything would be lost with the test: a mark, an absence or an approved copy."""
	return any(
		result.absent or result.published_on or any(mark.state != "Pending" for mark in result.marks)
		for result in results.values()
	)


def _sheet(exam) -> dict:
	results = _results(exam.name)
	rows, missing = [], 0
	for user in _enrolled(exam.batch):
		result = results.get(user.name)
		absent = bool(result and result.absent)
		cells = _cells(exam, result)
		if not absent:
			missing += sum(cell["state"] == "Pending" for cell in cells.values())
		rows.append({"member": user.name, "member_name": user.full_name, "absent": absent, "marks": cells})
	return {
		"exam": exam.name,
		"batch": exam.batch,
		"title": exam.title,
		"status": exam.status,
		"return_note": exam.return_note,
		"can_edit": exam.status != "Awaiting Approval",
		"can_approve": can_approve_exam(),
		"can_edit_details": _can_edit_details(exam),
		"can_delete": not _has_marks(results),
		"exam_date": exam.exam_date,
		"syllabus": exam.syllabus,
		"sections": [{"subject": s.subject, "max_marks": s.max_marks} for s in exam.sections],
		"rows": rows,
		"missing": missing,
	}


@frappe.whitelist()
def get_marks_sheet(exam: str) -> dict:
	doc = frappe.get_doc("LMS Exam", exam)
	_require_work(doc.batch)
	return _sheet(doc)


def _parse_score(value, maximum: int, member: str, subject: str) -> tuple[str, float]:
	"""(state, score) for what was typed: blank, NT, or a number from 0 to the maximum."""
	text = str("" if value is None else value).strip()
	if not text:
		return "Pending", 0
	if text.upper() == "NT":
		return "Not Taken", 0
	try:
		score = float(text)
	except ValueError:
		score = math.nan
	if not (math.isfinite(score) and 0 <= score <= maximum):
		frappe.throw(
			_("{0}, {1}: enter a number from 0 to {2}, or NT.").format(member, subject, maximum)
		)
	return "Scored", score


def _lock_exam(exam: str):
	"""Changes to one exam and its marks happen one at a time."""
	doc = frappe.get_doc("LMS Exam", exam, for_update=True)
	_require_work(doc.batch)
	return doc


@frappe.whitelist(methods=["POST"])
def save_marks(exam: str, cells: list | str) -> dict:
	"""Write only the cells sent, so two people working on different columns both keep theirs."""
	doc = _lock_exam(exam)
	if doc.status == "Awaiting Approval":
		frappe.throw(_("This test is awaiting approval. Ask an admin to return it first."))
	names = {user.name: user.full_name for user in _enrolled(doc.batch)}
	maximum = {section.subject: section.max_marks for section in doc.sections}

	changes: dict[str, list] = {}
	for cell in frappe.parse_json(cells) if isinstance(cells, str) else cells:
		if cell.get("member") not in names:
			frappe.throw(_("{0} is not a student of this batch.").format(cell.get("member")))
		changes.setdefault(cell["member"], []).append(cell)

	for member, sent in changes.items():
		name = _result_of(exam, member)
		if name:
			result = frappe.get_doc("LMS Exam Result", name, for_update=True)
		else:
			result = frappe.get_doc({"doctype": "LMS Exam Result", "exam": exam, "member": member})
		rows = {mark.subject: mark for mark in result.marks}
		for cell in sent:
			if "absent" in cell:
				result.absent = 1 if cell["absent"] else 0
				continue
			subject = cell.get("subject")
			if subject not in maximum:
				frappe.throw(_("{0} is not a section of this test.").format(subject))
			state, score = _parse_score(cell.get("value"), maximum[subject], names[member], subject)
			mark = rows.get(subject) or result.append("marks", {"subject": subject})
			rows[subject] = mark
			mark.state, mark.score = state, score
		result.save(ignore_permissions=True)

	if changes and doc.status == "Published":
		# The students keep seeing the approved copy until this is approved again.
		doc.status = "Draft"
		doc.save(ignore_permissions=True)
	return _sheet(doc)


@frappe.whitelist(methods=["POST"])
def update_exam(exam: str, title: str, exam_date: str, syllabus: str = "") -> dict:
	doc = _lock_exam(exam)
	if not _can_edit_details(doc):
		frappe.throw(_("Only an admin can edit a submitted or published test."), frappe.PermissionError)
	doc.title = title.strip()
	doc.exam_date = exam_date
	doc.syllabus = syllabus
	doc.save(ignore_permissions=True)
	return _sheet(doc)


@frappe.whitelist(methods=["POST"])
def delete_exam(exam: str) -> None:
	"""Remove a test made by mistake. One that holds marks is kept."""
	doc = _lock_exam(exam)
	results = _results(exam)
	if _has_marks(results):
		frappe.throw(_("This test has marks, so it can't be deleted."))
	for result in results.values():
		frappe.delete_doc("LMS Exam Result", result.name, ignore_permissions=True)
	frappe.delete_doc("LMS Exam", doc.name, ignore_permissions=True)


def _require_complete(exam):
	"""Every enrolled student is marked, absent or excused in every section."""
	sheet = _sheet(exam)
	if not sheet["rows"]:
		frappe.throw(_("This batch has no students."))
	unmarked = [
		row["member_name"]
		for row in sheet["rows"]
		if not row["absent"] and any(cell["state"] == "Pending" for cell in row["marks"].values())
	]
	if unmarked:
		frappe.throw(_("Marks are missing for {0}.").format(", ".join(unmarked)))


def _require_approver():
	if not can_approve_exam():
		frappe.throw(_("Only an admin can approve test results."), frappe.PermissionError)


def _require_status(exam, *allowed: str):
	if exam.status not in allowed:
		frappe.throw(_("This cannot be done while the test is {0}.").format(_(exam.status)))


@frappe.whitelist(methods=["POST"])
def submit_exam(exam: str) -> None:
	doc = _lock_exam(exam)
	_require_status(doc, "Draft", "Announced")
	_require_complete(doc)
	doc.status = "Awaiting Approval"
	doc.return_note = None
	doc.save(ignore_permissions=True)


@frappe.whitelist(methods=["POST"])
def return_exam(exam: str, note: str) -> None:
	_require_approver()
	doc = _lock_exam(exam)
	_require_status(doc, "Awaiting Approval")
	doc.status = "Draft"
	doc.return_note = note
	doc.save(ignore_permissions=True)


def _summary(exam, result) -> dict:
	"""One student's marks and totals, as they would be published now."""
	absent = bool(result.absent)
	# Marks typed before the student was ticked absent are not part of the result.
	cells = _cells(exam, None if absent else result)
	sections = [
		{"subject": s.subject, "max_marks": s.max_marks, **cells[s.subject]} for s in exam.sections
	]
	scored = [] if absent else [s for s in sections if s["state"] == "Scored"]
	out_of = sum(s["max_marks"] for s in scored)
	total = round(sum(s["score"] for s in scored), 2) if scored else None
	return {
		"sections": sections,
		"absent": absent,
		"total": total,
		"out_of": out_of,
		"percentage": round(total * 100 / out_of, 2) if out_of else None,
		"rank": None,
	}


def _previous_percentage(exam, member: str) -> float | None:
	"""The approved percentage of the student's last monthly test before this one."""
	earlier = frappe.get_all(
		"LMS Exam",
		{"batch": exam.batch, "kind": "Monthly", "exam_date": ("<", exam.exam_date)},
		pluck="name",
		order_by="exam_date desc, creation desc",
	)
	for name in earlier:
		value = frappe.db.get_value(
			"LMS Exam Result", {"exam": name, "member": member}, "published_snapshot"
		)
		percentage = frappe.parse_json(value).get("percentage") if value else None
		if percentage is not None:
			return percentage
	return None


@frappe.whitelist(methods=["POST"])
def approve_exam(exam: str) -> None:
	"""Publish: copy each result into the snapshot that students and reports read."""
	_require_approver()
	doc = _lock_exam(exam)
	_require_status(doc, "Awaiting Approval")
	# Again, since a student may have joined the batch after it was submitted.
	_require_complete(doc)

	results = _results(doc.name)
	enrolled = [user.name for user in _enrolled(doc.batch)]
	summaries = {member: _summary(doc, results[member]) for member in enrolled}
	ranked = [s["percentage"] for s in summaries.values() if s["percentage"] is not None]
	now = frappe.utils.now_datetime()
	for member, summary in summaries.items():
		if summary["percentage"] is not None:
			summary["rank"] = 1 + sum(other > summary["percentage"] for other in ranked)
		result = results[member]
		result.published_snapshot = frappe.as_json(summary)
		result.published_on = now
		result.save(ignore_permissions=True)

	doc.status = "Published"
	doc.return_note = None
	doc.approved_by = frappe.session.user
	doc.approved_on = now
	doc.flags.approving = True
	doc.save(ignore_permissions=True)


def _without_rank(summary: dict) -> dict:
	return {key: value for key, value in summary.items() if key != "rank"}


def _published(filters: dict) -> list[dict]:
	"""Approved results with their test, oldest test first. Only the approved copy is read."""
	rows = frappe.get_all(
		"LMS Exam Result",
		{"published_on": ("is", "set"), **filters},
		["exam", "member", "member_name", "published_snapshot"],
	)
	exams = {
		exam.name: exam
		for exam in frappe.get_all(
			"LMS Exam", {"name": ("in", [r.exam for r in rows])}, [*LIST_FIELDS, "creation"]
		)
	}
	rows.sort(key=lambda r: (exams[r.exam].exam_date, exams[r.exam].creation))
	published = [
		{
			"exam": r.exam,
			"title": exams[r.exam].title,
			"kind": exams[r.exam].kind,
			"exam_date": exams[r.exam].exam_date,
			"batch": exams[r.exam].batch,
			"member": r.member,
			"member_name": r.member_name,
			**frappe.parse_json(r.published_snapshot),
		}
		for r in rows
	]
	for row in published:
		row["change"] = _change(exams[row["exam"]], row["member"], row["percentage"])
	return published


def _change(exam, member: str, percentage: float | None) -> float | None:
	"""Against the last monthly test as it stands now, so a later correction shows."""
	if exam.kind != "Monthly" or percentage is None:
		return None
	previous = _previous_percentage(exam, member)
	return None if previous is None else round(percentage - previous, 2)


@frappe.whitelist()
def my_results() -> list[dict]:
	"""The caller's own approved results, newest first."""
	return [_without_rank(r) for r in reversed(_published({"member": frappe.session.user}))]


@frappe.whitelist()
def mark_list(exam: str) -> dict:
	doc = frappe.get_doc("LMS Exam", exam)
	_require_work(doc.batch)
	# Only the latest approval: a student who has since left keeps an older copy.
	rows = _published({"exam": exam, "published_on": doc.approved_on}) if doc.approved_on else []
	rows.sort(key=lambda r: (r["rank"] is None, r["rank"] or 0, r["member_name"]))
	return {
		"title": doc.title,
		"batch_title": frappe.db.get_value("LMS Batch", doc.batch, "title"),
		"exam_date": doc.exam_date,
		"sections": [{"subject": s.subject, "max_marks": s.max_marks} for s in doc.sections],
		"rows": rows,
	}


@frappe.whitelist()
def progress_report(member: str, batch: str) -> dict:
	"""One student's approved results in a batch: for its staff, or for the student."""
	staff = can_work_exam(batch)
	if not staff and member != frappe.session.user:
		frappe.throw(_("You can only see your own results."), frappe.PermissionError)
	names = frappe.get_all("LMS Exam", {"batch": batch}, pluck="name")
	results = _published({"member": member, "exam": ("in", names)})
	return {
		"member_name": frappe.db.get_value("User", member, "full_name"),
		"batch_title": frappe.db.get_value("LMS Batch", batch, "title"),
		"results": results if staff else [_without_rank(r) for r in results],
	}


def report_card_data(exam: str, member: str) -> dict:
	"""Everything one student's report card shows. Holds nothing about anyone else.

	Not whitelisted: it reads marks before approval, so the caller checks who is asking."""
	doc = frappe.get_doc("LMS Exam", exam)
	name = _result_of(exam, member)
	if not name:
		frappe.throw(_("No marks have been entered for this student."))
	summary = _summary(doc, frappe.get_doc("LMS Exam Result", name))

	earlier = frappe.get_all(
		"LMS Exam",
		{"batch": doc.batch, "kind": "Monthly", "exam_date": ("<", doc.exam_date)},
		pluck="name",
	)
	history = [
		{"title": r["title"], "exam_date": r["exam_date"], "percentage": r["percentage"]}
		for r in _published({"member": member, "exam": ("in", earlier)})
		if r["percentage"] is not None
	][-6:]
	change = None
	if doc.kind == "Monthly" and history and summary["percentage"] is not None:
		change = round(summary["percentage"] - history[-1]["percentage"], 2)
	scored = [] if summary["absent"] else [s for s in summary["sections"] if s["state"] == "Scored"]
	weakest = min(scored, key=lambda s: s["score"] / s["max_marks"], default=None)
	return {
		"student_name": frappe.db.get_value("User", member, "full_name"),
		"batch_title": frappe.db.get_value("LMS Batch", doc.batch, "title"),
		"exam_title": doc.title,
		"exam_date": doc.exam_date,
		"sections": summary["sections"],
		"total": summary["total"],
		"out_of": summary["out_of"],
		"percentage": summary["percentage"],
		"change": change,
		"weakest_subject": weakest and weakest["subject"],
		"history": history,
	}
