"""Paper tests: staff create them and enter marks, an admin approves, students read.

The LMS Exam doctypes grant nothing to LMS roles, so these methods are the only way in
and each one checks who is calling.
"""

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


@frappe.whitelist()
def list_exams(batch: str | None = None) -> list[dict]:
	"""The tests the caller works on. Anyone who works on none is refused."""
	filters = {}
	if batch:
		_require_work(batch)
		filters["batch"] = batch
	elif not can_approve_exam():
		taught = frappe.get_all(
			"Course Instructor",
			{"parenttype": "LMS Batch", "instructor": frappe.session.user},
			pluck="parent",
		)
		if not taught:
			frappe.throw(_("You do not work on any tests."), frappe.PermissionError)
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
