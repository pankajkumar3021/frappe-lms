# Copyright (c) 2026, Frappe and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class LMSExam(Document):
	def validate(self):
		self.validate_sections()
		self.validate_publishing()

	def validate_sections(self):
		subjects = [(section.subject or "").strip() for section in self.sections]
		if not subjects:
			frappe.throw(_("A test needs at least one section."))
		if len(set(subjects)) != len(subjects) or not all(subjects):
			frappe.throw(_("Each section needs its own subject."))
		if any(section.max_marks < 1 for section in self.sections):
			frappe.throw(_("Maximum marks must be at least 1."))

	def validate_publishing(self):
		"""Only approve_exam publishes, so that nothing reaches a student unapproved."""
		previous = self.get_doc_before_save()
		newly = self.status == "Published" and (not previous or previous.status != "Published")
		if newly and not self.flags.approving:
			frappe.throw(_("A test is published by approving it."))
