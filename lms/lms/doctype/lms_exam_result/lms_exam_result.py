# Copyright (c) 2026, Frappe and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class LMSExamResult(Document):
	pass


def on_doctype_update():
	"""One result per exam and student. Not held in the name, which would go stale
	when a user is renamed."""
	frappe.db.add_unique("LMS Exam Result", ["exam", "member"])
