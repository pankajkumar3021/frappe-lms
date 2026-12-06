"""Programme details page at /programmes/<program_name>, one template for every programme.

Only a published programme is shown. The courses listed are the published ones, so a draft
course never appears on a public page.
"""

import json
from pathlib import Path

import frappe

SUBJECTS_FILE = Path(__file__).resolve().parent.parent / "lms" / "data" / "cbse_subjects.json"

STANDARD_TESTS_OVERVIEW = (
	"<p>Regular tests run alongside the lessons. <b>Weekly tests</b> build exam stamina and time "
	"management and show which topics need attention early. <b>Monthly tests</b> show how your "
	"understanding has grown and where to focus next. Every chapter also has a quiz, so mistakes "
	"are corrected while the topic is fresh.</p>"
)


def get_context(context):
	context.no_cache = 1
	name = frappe.form_dict.program_name
	program = frappe.db.get_value(
		"LMS Program",
		name,
		[
			"name",
			"title",
			"published",
			"tagline",
			"description",
			"highlights",
			"tests_overview",
			"details_pdf_url",
		],
		as_dict=True,
	)
	if not program or not program.published:
		raise frappe.PageDoesNotExistError

	courses = []
	for row in frappe.get_all(
		"LMS Program Course", {"parent": name, "parenttype": "LMS Program"}, ["course"], order_by="idx"
	):
		course = frappe.db.get_value(
			"LMS Course", row.course, ["name", "title", "short_introduction", "published"], as_dict=True
		)
		if course and course.published:
			courses.append(course)

	context.subjects = subjects_for(program.title, courses)
	context.title = program.title
	context.program = {
		"title": program.title,
		"tagline": program.tagline or "",
		"description": program.description or "",
		"highlights": [line.strip() for line in (program.highlights or "").splitlines() if line.strip()],
		"tests_overview": program.tests_overview or STANDARD_TESTS_OVERVIEW,
		"details_pdf_url": program.details_pdf_url or "",
	}
	context.courses = courses


def subjects_for(programme_title, courses):
	"""The subjects the CBSE master syllabus lists for this class, each with its course if one is published.

	A course matches a subject by the part of its title after the dash, so "Class 10-Social Science"
	matches "Social Science" and not "Science".
	"""
	data = json.loads(SUBJECTS_FILE.read_text(encoding="utf-8"))
	by_label = {}
	for course in courses:
		label = course.title.split("-", 1)[-1].strip().lower()
		by_label.setdefault(label, course)
	result = []
	for subject in data["programmes"].get(programme_title, []):
		course = by_label.get(subject["label"].lower())
		result.append({"label": subject["label"], "course": course})
	return result
