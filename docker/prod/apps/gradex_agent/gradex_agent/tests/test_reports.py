from datetime import timedelta
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import now_datetime

from gradex_agent import reports
from gradex_agent.tests.utils import make_batch, make_user

DONE = "gradex-student@example.com"
PENDING = "gradex-student2@example.com"
TITLE = "Gradex Test 10A"


class TestReports(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for email in (DONE, PENDING):
			make_user(email)

	def setUp(self):
		frappe.db.savepoint("reports_test")
		self.addCleanup(frappe.db.rollback, save_point="reports_test")
		patcher = patch.object(frappe.db, "commit")
		patcher.start()
		self.addCleanup(patcher.stop)
		self.assignment = frappe.get_doc(
			{
				"doctype": "LMS Assignment",
				"title": "Gradex test essay",
				"question": "Write.",
				"type": "Text",
			}
		).insert(ignore_permissions=True)
		make_batch(TITLE, [DONE, PENDING], [self.assignment.name])

	def submit(self, user):
		frappe.get_doc(
			{
				"doctype": "LMS Assignment Submission",
				"assignment": self.assignment.name,
				"member": user,
				"type": "Text",
				"answer": "done",
			}
		).insert(ignore_permissions=True)

	def mine(self, rows) -> list:
		return [r for r in rows if r["class_name"] == TITLE]

	def test_pending_submissions(self):
		self.submit(DONE)
		self.assertEqual(
			self.mine(reports.pending_submissions()),
			[
				{
					"class_name": TITLE,
					"assignment_title": "Gradex test essay",
					"student_names": ["gradex-student2"],
				}
			],
		)
		self.submit(PENDING)
		self.assertEqual(self.mine(reports.pending_submissions()), [])

	def test_names_carry_no_email(self):
		frappe.db.set_value("User", PENDING, "full_name", PENDING)
		self.assertNotIn("@", str(self.mine(reports.pending_submissions())))
		self.last_active(PENDING, 20)
		self.assertNotIn("@", str(self.mine(reports.inactive_students())))

	def last_active(self, user, days):
		when = now_datetime() - timedelta(days=days, minutes=1) if days is not None else None
		frappe.db.set_value("User", user, "last_active", when)

	def test_inactive_students(self):
		self.last_active(DONE, 13)
		self.last_active(PENDING, 15)
		self.assertEqual(
			self.mine(reports.inactive_students()),
			[{"name": "gradex-student2", "class_name": TITLE, "days_inactive": 15}],
		)
		self.assertEqual(len(self.mine(reports.inactive_students(days=10))), 2)

	def test_a_student_who_never_signed_in_counts_from_account_creation(self):
		self.last_active(DONE, 1)
		self.last_active(PENDING, None)
		frappe.db.set_value("User", PENDING, "creation", now_datetime() - timedelta(days=30, minutes=1))
		self.assertEqual(
			self.mine(reports.inactive_students()),
			[{"name": "gradex-student2", "class_name": TITLE, "days_inactive": 30}],
		)

	def test_disabled_students_are_left_out(self):
		self.last_active(PENDING, 20)
		frappe.db.set_value("User", PENDING, "enabled", 0)
		self.assertNotIn("gradex-student2", str(self.mine(reports.inactive_students())))
		self.assertNotIn("gradex-student2", str(self.mine(reports.pending_submissions())))

	def test_redact_keeps_dates(self):
		for text in (
			"by 2030-01-27.",
			"2030-01-27 17:00",
			"2030-01-27T17:00:00",
			"27/01/2030 5pm",
			"7-1-30 or 2030-01-28",
		):
			with self.subTest(text=text):
				self.assertEqual(reports.redact(text), text)
		for text in ("a.2030-01-27@b.com", "+91 98765 43210", "2030-01-27-98765", "9876543210"):
			with self.subTest(text=text):
				self.assertNotRegex(reports.redact(text), r"@|98765")
		self.assertEqual(reports.redact(None), "")

	def test_redact_keeps_school_years_and_class_numbers(self):
		for text in (
			"Class 9 2026-27 Maths notes",
			"Class 10 2026-27 Maths notes",
			"Unit test 1 - 2026-27",
			"Class 9 2026-2027",
			"Class 9 2026\u201327 (2027-28)",
			"Class 10/2026-27",
			"Class 9 10 11 12 2026",
			"Room 101 2026-27",
			"Chapters 1 2 3 4 5 6 7 8 9 10",
			"2026-27",
		):
			with self.subTest(text=text):
				self.assertEqual(reports.redact(text), text)

	def test_redact_still_removes_phones(self):
		for number in (
			"98765 - 43210",
			"+91 - 98765 - 43210",
			"+91 98765-43210",
			"98765/43210",
			"98765,43210",
			"98765_43210",
			"987654 \u2013 3210",
			"98765\n43210",
			"\uff19\uff18\uff17\uff16\uff15 \uff14\uff13\uff12\uff11\uff10",
			"(080) 2345 6789",
			"080-23456789",
			"9876543210",
			"2345678",
			"98 2026 5432",
			"98 76 54 32 10",
			"9 8 7 6 5 4 3 2 1 0",
			"2098765432",
			"2044-2051",
		):
			with self.subTest(number=number):
				self.assertEqual(reports.redact(f"call {number} ok"), "call [removed] ok")
				self.assertEqual(reports.redact(f"2026-27 call {number}"), "2026-27 call [removed]")
		self.assertNotRegex(reports.redact("2026-27 98765 43210"), "98765|43210")
		self.assertNotRegex(reports.redact("98765 43210 2026-27"), "98765|43210")
