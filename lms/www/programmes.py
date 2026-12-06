"""Programme index at /programmes: every published programme, one card each.

Drafts are left out, so an unpublished programme never appears on a public page.
"""

import frappe


def get_context(context):
	context.no_cache = 1
	context.title = "Programmes"
	context.programmes = frappe.get_all(
		"LMS Program",
		{"published": 1},
		["name", "title", "tagline", "course_count"],
		order_by="title asc",
	)
