import frappe

from lms.lms.exam_split import seed_exam_split
from lms.lms.exams import create_exam, get_marks_sheet, list_exams, save_marks
from lms.lms.raven_chat import ensure_chat_admin_role
from lms.lms.test_helpers import BaseTestUtils


def as_user(user, method, *args, **kwargs):
	previous = frappe.session.user
	frappe.set_user(user)
	try:
		return method(*args, **kwargs)
	finally:
		frappe.set_user(previous)


class ExamTestCase(BaseTestUtils):
	"""Every test gets its own Class 10 batch with the same two students."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		seed_exam_split()
		ensure_chat_admin_role()

		def user(key, roles):
			return cls._create_user(f"exam-{key}@example.com", key.title(), "Exam", roles).name

		cls.instructor = user("instructor", ["Course Creator"])
		cls.admin = user("admin", ["Admin"])
		cls.moderator = user("moderator", ["Moderator"])
		cls.s1 = user("sone", ["LMS Student"])
		cls.s2 = user("stwo", ["LMS Student"])
		cls.outsider = user("outsider", ["LMS Student"])
		cls.course = cls._create_course("Exam Course", instructor=cls.instructor).name

	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		self.batch = self._create_batch(
			self.course, instructor=self.instructor, evaluator=None, title=f"Exam {frappe.generate_hash(length=8)}"
		).name
		frappe.db.set_value("LMS Batch", self.batch, "class_level", "Class 10")
		for student in (self.s1, self.s2):
			self._create_batch_enrollment(student, self.batch)

	def new_exam(self, date="2027-01-10", kind="Monthly"):
		return as_user(self.instructor, create_exam, self.batch, "Jan", kind, date)


class TestExam(ExamTestCase):
	def test_monthly_exam_takes_the_class_sections(self):
		doc = frappe.get_doc("LMS Exam", self.new_exam())
		self.assertEqual([s.max_marks for s in doc.sections], [25, 25, 25, 25])
		self.assertEqual(doc.status, "Draft")

	def test_only_staff_create_and_list(self):
		for user in (self.s1, self.outsider):
			with self.assertRaises(frappe.PermissionError):
				as_user(user, create_exam, self.batch, "Jan", "Monthly", "2027-01-10")
			with self.assertRaises(frappe.PermissionError):
				as_user(user, list_exams, self.batch)
			with self.assertRaises(frappe.PermissionError):
				as_user(user, list_exams)
		name = self.new_exam()
		for user in (self.instructor, self.admin, self.moderator):
			self.assertIn(name, [e["name"] for e in as_user(user, list_exams, self.batch)])
			self.assertIn(name, [e["name"] for e in as_user(user, list_exams)])

	def test_no_sections_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			as_user(self.instructor, create_exam, self.batch, "Unit", "Other", "2027-01-10")

	def test_status_cannot_be_published_directly(self):
		doc = frappe.get_doc("LMS Exam", self.new_exam())
		doc.status = "Published"
		with self.assertRaises(frappe.ValidationError):
			doc.save()


def cell(member, subject, value):
	return {"member": member, "subject": subject, "value": value}


def row_of(sheet, member):
	return next(row for row in sheet["rows"] if row["member"] == member)


class MarksTestCase(ExamTestCase):
	def setUp(self):
		super().setUp()
		self.exam = self.new_exam()

	def save(self, user, cells, exam=None):
		return as_user(user, save_marks, exam or self.exam, cells)


class TestMarks(MarksTestCase):
	def test_blank_is_not_zero(self):
		sheet = self.save(self.instructor, [cell(self.s1, "Maths", "0"), cell(self.s1, "English", "")])
		marks = row_of(sheet, self.s1)["marks"]
		self.assertEqual(marks["Maths"], {"state": "Scored", "score": 0})
		self.assertEqual(marks["English"]["state"], "Pending")
		self.assertEqual(sheet["missing"], 7)

	def test_not_taken_absent_and_clearing(self):
		self.save(self.instructor, [cell(self.s1, "Maths", "NT"), cell(self.s1, "English", "12.5")])
		sheet = self.save(self.instructor, [{"member": self.s2, "absent": True}, cell(self.s1, "English", "")])
		self.assertEqual(row_of(sheet, self.s1)["marks"]["Maths"]["state"], "Not Taken")
		self.assertEqual(row_of(sheet, self.s1)["marks"]["English"]["state"], "Pending")
		self.assertTrue(row_of(sheet, self.s2)["absent"])
		self.assertEqual(sheet["missing"], 3)

	def test_bad_scores_are_refused(self):
		for bad in ("-1", "26", "abc", "nan", "inf"):
			with self.assertRaises(frappe.ValidationError):
				self.save(self.instructor, [cell(self.s1, "Maths", bad)])
		with self.assertRaises(frappe.ValidationError):
			self.save(self.instructor, [cell(self.s1, "Astrology", "5")])

	def test_two_saves_keep_both_columns(self):
		self.save(self.instructor, [cell(self.s1, "Maths", "20")])
		sheet = self.save(self.moderator, [cell(self.s1, "English", "18")])
		self.assertEqual(row_of(sheet, self.s1)["marks"]["Maths"]["score"], 20)
		self.assertEqual(row_of(sheet, self.s1)["marks"]["English"]["score"], 18)

	def test_students_cannot_read_or_write_the_sheet(self):
		for user in (self.s1, self.outsider):
			with self.assertRaises(frappe.PermissionError):
				as_user(user, get_marks_sheet, self.exam)
			with self.assertRaises(frappe.PermissionError):
				self.save(user, [cell(self.s1, "Maths", "25")])

	def test_member_outside_batch_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			self.save(self.instructor, [cell(self.outsider, "Maths", "5")])

	def test_sections_frozen_once_marks_exist(self):
		self.save(self.instructor, [cell(self.s1, "Maths", "5")])
		doc = frappe.get_doc("LMS Exam", self.exam)
		doc.sections[0].max_marks = 50
		with self.assertRaises(frappe.ValidationError):
			doc.save()
