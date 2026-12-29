import frappe

from lms.lms.exam_split import class_from_title, default_sections, seed_exam_split
from lms.lms.test_helpers import BaseTestUtils


class TestExamSplit(BaseTestUtils):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		seed_exam_split()
		instructor = cls._create_user("split-instr@example.com", "Ina", "Split", ["Course Creator"]).name
		course = cls._create_course("Exam Split Course", instructor=instructor).name
		cls.batch = cls._create_batch(
			course, instructor=instructor, evaluator=None, title="Exam Split Batch"
		).name

	def subjects(self, class_level, stream=""):
		frappe.db.set_value("LMS Batch", self.batch, {"class_level": class_level, "stream": stream})
		return [section["subject"] for section in default_sections(self.batch)]

	def test_class_from_title(self):
		self.assertEqual(class_from_title("Class 10 (2026-27) · Motipur"), ("Class 10", ""))
		self.assertEqual(class_from_title("Class 11 PCB (2026-27) · Muzaffarpur"), ("Class 11", "PCB"))
		self.assertEqual(class_from_title("Under Class 5 (2026-27) · Motipur"), ("Under Class 5", ""))
		self.assertEqual(class_from_title("Spoken English"), ("", ""))

	def test_default_sections(self):
		self.assertEqual(self.subjects("Class 6"), ["English", "Maths", "Science", "General Knowledge"])
		self.assertEqual(self.subjects("Class 10"), ["English", "Maths", "Science", "Social Science"])
		self.assertEqual(self.subjects("Class 12", "PCM"), ["Maths", "Physics", "Chemistry"])
		self.assertEqual(self.subjects("Class 12", "PCB"), ["Physics", "Chemistry", "Biology"])
		self.assertEqual(self.subjects("Under Class 5"), ["English", "Maths", "General Knowledge"])
		self.assertEqual(self.subjects(""), [])
