# Copyright (c) 2026, Frappe and Contributors
# For license information, please see license.txt

import frappe
from frappe.tests.utils import FrappeTestCase

from lms.www import programme


class TestProgrammePage(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.program = frappe.get_doc(
			{
				"doctype": "LMS Program",
				"title": f"Programme Page {frappe.generate_hash(length=6)}",
				"tagline": "A test programme",
				"description": "<p>Hello</p><script>alert(1)</script>",
				"highlights": "First point\n\nSecond point\n",
			}
		).insert()

	def tearDown(self):
		frappe.set_user("Administrator")

	def _context(self, name):
		frappe.form_dict.program_name = name
		context = frappe._dict()
		programme.get_context(context)
		return context

	def test_draft_programme_is_not_found(self):
		with self.assertRaises(frappe.PageDoesNotExistError):
			self._context(self.program.name)

	def test_published_programme_renders_details_and_highlights(self):
		self.program.db_set("published", 1)
		context = self._context(self.program.name)
		self.assertEqual(context.program["title"], self.program.title)
		self.assertEqual(context.program["tagline"], "A test programme")
		self.assertEqual(context.program["highlights"], ["First point", "Second point"])
		self.assertEqual(context.courses, [])

	def test_description_is_sanitised_on_save(self):
		self.assertIn("<p>Hello</p>", self.program.description)
		self.assertNotIn("<script>", self.program.description)

	def test_blank_tests_overview_falls_back_to_standard_text(self):
		self.program.db_set("published", 1)
		context = self._context(self.program.name)
		self.assertEqual(context.program["tests_overview"], programme.STANDARD_TESTS_OVERVIEW)

	def test_draft_courses_are_not_listed(self):
		course = frappe.get_doc(
			{
				"doctype": "LMS Course",
				"title": f"Programme Page Course {frappe.generate_hash(length=6)}",
				"short_introduction": "Short",
				"description": "Description",
				"published": 0,
			}
		).insert()
		self.program.append("program_courses", {"course": course.name})
		self.program.save()
		self.program.db_set("published", 1)
		context = self._context(self.program.name)
		self.assertEqual(context.courses, [])


class TestProgrammeIndex(FrappeTestCase):
	def test_index_lists_only_published_programmes(self):
		from lms.www import programmes

		draft = frappe.get_doc(
			{"doctype": "LMS Program", "title": f"Index Draft {frappe.generate_hash(length=6)}"}
		).insert()
		published = frappe.get_doc(
			{
				"doctype": "LMS Program",
				"title": f"Index Live {frappe.generate_hash(length=6)}",
				"published": 1,
			}
		).insert()
		context = frappe._dict()
		programmes.get_context(context)
		names = [p.name for p in context.programmes]
		self.assertIn(published.name, names)
		self.assertNotIn(draft.name, names)
