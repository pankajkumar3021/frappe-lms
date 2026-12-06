"""Programme details page at /programmes/<program_name>, one template for every programme.

Only a published programme is shown. The courses listed are the published ones, so a draft
course never appears on a public page.
"""

import frappe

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
		["name", "title", "published", "tagline", "description", "highlights", "tests_overview"],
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

	context.title = program.title
	context.program = {
		"title": program.title,
		"tagline": program.tagline or "",
		"description": program.description or "",
		"highlights": [line.strip() for line in (program.highlights or "").splitlines() if line.strip()],
		"tests_overview": program.tests_overview or STANDARD_TESTS_OVERVIEW,
	}
	context.courses = courses
