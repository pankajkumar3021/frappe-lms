# Copyright (c) 2026, Frappe and contributors
# For license information, please see license.txt

import hashlib

from frappe.model.document import Document


def result_name(exam: str, member: str) -> str:
	"""One name per exam and student, so the primary key refuses a second result."""
	return hashlib.sha256(f"{exam}\n{member}".encode()).hexdigest()[:20]


class LMSExamResult(Document):
	def autoname(self):
		self.name = result_name(self.exam, self.member)
