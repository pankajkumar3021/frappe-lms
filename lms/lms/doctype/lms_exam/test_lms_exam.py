import frappe

from lms.lms.exam_split import seed_exam_split
from lms.lms.exams import (
	approve_exam,
	create_exam,
	delete_exam,
	exam_batches,
	get_marks_sheet,
	list_exams,
	mark_list,
	my_results,
	progress_report,
	report_card_data,
	return_exam,
	save_marks,
	submit_exam,
	update_exam,
)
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

	def test_exam_batches_are_the_ones_the_caller_works_on(self):
		self.assertIn(self.batch, [b["name"] for b in as_user(self.instructor, exam_batches)])
		self.assertIn(self.batch, [b["name"] for b in as_user(self.admin, exam_batches)])
		with self.assertRaises(frappe.PermissionError):
			as_user(self.s1, exam_batches)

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
		self.assertEqual(sheet["batch"], self.batch)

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


SUBJECTS = ("English", "Maths", "Science", "Social Science")


class PublishingTestCase(MarksTestCase):
	def fill(self, scores=None, exam=None):
		scores = scores or {self.s1: 20, self.s2: 10}
		cells = [cell(m, subject, str(v)) for m, v in scores.items() for subject in SUBJECTS]
		self.save(self.instructor, cells, exam)

	def publish(self, scores=None, exam=None):
		self.fill(scores, exam)
		as_user(self.instructor, submit_exam, exam or self.exam)
		as_user(self.admin, approve_exam, exam or self.exam)

	def snap(self, member, exam=None):
		value = frappe.db.get_value(
			"LMS Exam Result", {"exam": exam or self.exam, "member": member}, "published_snapshot"
		)
		return frappe.parse_json(value) if value else None

	def score(self, member, subject):
		return next(s["score"] for s in self.snap(member)["sections"] if s["subject"] == subject)

	def change(self, member, exam=None):
		rows = as_user(self.instructor, progress_report, member, self.batch)["results"]
		return next(r["change"] for r in rows if r["exam"] == (exam or self.exam))

	def status(self):
		return frappe.db.get_value("LMS Exam", self.exam, "status")


class TestApproval(PublishingTestCase):
	def test_submit_needs_every_cell(self):
		with self.assertRaises(frappe.ValidationError):
			as_user(self.instructor, submit_exam, self.exam)

	def test_teacher_cannot_approve(self):
		self.fill()
		as_user(self.instructor, submit_exam, self.exam)
		for user in (self.instructor, self.s1):
			with self.assertRaises(frappe.PermissionError):
				as_user(user, approve_exam, self.exam)
		self.assertIsNone(self.snap(self.s1))

	def test_only_awaiting_tests_are_approved_and_they_are_frozen(self):
		self.fill()
		with self.assertRaises(frappe.ValidationError):
			as_user(self.admin, approve_exam, self.exam)
		as_user(self.instructor, submit_exam, self.exam)
		with self.assertRaises(frappe.ValidationError):
			self.save(self.instructor, [cell(self.s1, "Maths", "1")])

	def test_approval_publishes_totals_rank_and_change(self):
		self.publish()
		first = self.snap(self.s1)
		self.assertEqual((first["total"], first["out_of"], first["percentage"]), (80, 100, 80.0))
		self.assertEqual((first["rank"], self.snap(self.s2)["rank"]), (1, 2))
		self.assertIsNone(self.change(self.s1))
		second = self.new_exam(date="2027-02-10")
		self.publish({self.s1: 22.5, self.s2: 22.5}, second)
		self.assertEqual(self.change(self.s1, second), 10.0)
		self.assertEqual((self.snap(self.s1, second)["rank"], self.snap(self.s2, second)["rank"]), (1, 1))

	def test_not_taken_and_absent(self):
		self.fill()
		self.save(self.instructor, [cell(self.s1, "Science", "NT"), {"member": self.s2, "absent": True}])
		as_user(self.instructor, submit_exam, self.exam)
		as_user(self.admin, approve_exam, self.exam)
		self.assertEqual((self.snap(self.s1)["total"], self.snap(self.s1)["out_of"]), (60, 75))
		absent = self.snap(self.s2)
		self.assertEqual((absent["absent"], absent["total"], absent["rank"]), (True, None, None))

	def test_correction_keeps_old_value_until_reapproved(self):
		self.publish()
		self.save(self.instructor, [cell(self.s1, "Maths", "25")])
		self.assertEqual(self.status(), "Draft")
		self.assertEqual(self.score(self.s1, "Maths"), 20)
		as_user(self.instructor, submit_exam, self.exam)
		as_user(self.admin, return_exam, self.exam, "check")
		self.assertEqual(self.status(), "Draft")
		self.assertEqual(frappe.db.get_value("LMS Exam", self.exam, "return_note"), "check")
		self.assertEqual(self.score(self.s1, "Maths"), 20)
		as_user(self.instructor, submit_exam, self.exam)
		as_user(self.admin, approve_exam, self.exam)
		self.assertEqual(self.score(self.s1, "Maths"), 25)

	def test_new_student_blocks_submit_and_approval(self):
		self.fill()
		as_user(self.instructor, submit_exam, self.exam)
		self._create_batch_enrollment(self.outsider, self.batch)
		with self.assertRaisesRegex(frappe.ValidationError, "Outsider"):
			as_user(self.admin, approve_exam, self.exam)
		as_user(self.admin, return_exam, self.exam, "new student")
		with self.assertRaisesRegex(frappe.ValidationError, "Outsider"):
			as_user(self.instructor, submit_exam, self.exam)

	def test_departed_student_is_ignored(self):
		self.fill({self.s1: 20})
		frappe.db.delete("LMS Batch Enrollment", {"batch": self.batch, "member": self.s2})
		as_user(self.instructor, submit_exam, self.exam)
		as_user(self.admin, approve_exam, self.exam)
		self.assertIsNotNone(self.snap(self.s1))
		self.assertIsNone(self.snap(self.s2))


class TestResults(PublishingTestCase):
	def mine(self):
		"""The student's results for this test's batch; other tests of this class leave theirs."""
		return [r for r in as_user(self.s1, my_results) if r["exam"] == self.exam]

	def test_student_sees_only_own_approved_results_without_rank(self):
		self.fill()
		self.assertEqual(self.mine(), [])
		as_user(self.instructor, submit_exam, self.exam)
		self.assertEqual(self.mine(), [])
		as_user(self.admin, approve_exam, self.exam)
		[result] = self.mine()
		self.assertEqual(result["total"], 80)
		self.assertNotIn("rank", result)
		own = as_user(self.s1, progress_report, self.s1, self.batch)
		self.assertNotIn("rank", own["results"][0])
		with self.assertRaises(frappe.PermissionError):
			as_user(self.s1, progress_report, self.s2, self.batch)
		with self.assertRaises(frappe.PermissionError):
			as_user(self.s1, mark_list, self.exam)

	def test_staff_mark_list_and_report_have_rank(self):
		self.publish()
		listed = as_user(self.instructor, mark_list, self.exam)
		self.assertEqual([r["member"] for r in listed["rows"]], [self.s1, self.s2])
		self.assertEqual(listed["rows"][0]["rank"], 1)
		report = as_user(self.admin, progress_report, self.s2, self.batch)
		self.assertEqual(report["results"][0]["rank"], 2)

	def test_report_card_data_holds_one_student(self):
		self.publish()
		second = self.new_exam(date="2027-02-10")
		self.fill(exam=second)
		self.save(self.instructor, [cell(self.s1, "Science", "5")], second)
		data = report_card_data(second, self.s1)
		self.assertEqual(data["weakest_subject"], "Science")
		self.assertEqual((data["total"], data["out_of"], data["percentage"]), (65, 100, 65.0))
		self.assertEqual(data["change"], -15.0)
		self.assertEqual([h["percentage"] for h in data["history"]], [80.0])
		self.assertNotIn("rank", data)
		self.assertNotIn(self.s2, frappe.as_json(data))


class TestReviewFindings(PublishingTestCase):
	def correct(self, cells):
		self.save(self.instructor, cells)
		as_user(self.instructor, submit_exam, self.exam)
		as_user(self.admin, approve_exam, self.exam)

	def test_departed_student_leaves_the_mark_list(self):
		self.publish()
		frappe.db.delete("LMS Batch Enrollment", {"batch": self.batch, "member": self.s1})
		self.correct([cell(self.s2, "Maths", "11")])
		rows = as_user(self.instructor, mark_list, self.exam)["rows"]
		self.assertEqual([(r["member"], r["rank"]) for r in rows], [(self.s2, 1)])

	def test_change_follows_a_later_correction_of_the_earlier_test(self):
		self.publish({self.s1: 1, self.s2: 1})
		second = self.new_exam(date="2027-02-10")
		self.publish({self.s1: 20, self.s2: 20}, second)
		self.correct([cell(self.s1, subject, "20") for subject in SUBJECTS])
		self.assertEqual(self.change(self.s1, second), 0)

	def test_correction_after_a_student_is_renamed(self):
		old = self._create_user(f"exam-old-{frappe.generate_hash(length=6)}@example.com", "Old", "Exam", []).name
		self._create_batch_enrollment(old, self.batch)
		self.save(self.instructor, [cell(old, "Maths", "10")])
		new = f"exam-new-{frappe.generate_hash(length=6)}@example.com"
		frappe.rename_doc("User", old, new, force=True)
		sheet = self.save(self.instructor, [cell(new, "Maths", "5")])
		self.assertEqual(row_of(sheet, new)["marks"]["Maths"]["score"], 5)
		self.assertEqual(frappe.db.count("LMS Exam Result", {"exam": self.exam, "member": new}), 1)

	def test_totals_are_rounded(self):
		self.fill()
		scores = ("12.1", "10.2", "3.3", "4.7")
		self.save(self.instructor, [cell(self.s1, s, v) for s, v in zip(SUBJECTS, scores, strict=True)])
		as_user(self.instructor, submit_exam, self.exam)
		as_user(self.admin, approve_exam, self.exam)
		self.assertEqual(self.snap(self.s1)["total"], 30.3)

	def test_absent_student_carries_no_scores(self):
		self.fill()
		self.save(self.instructor, [{"member": self.s1, "absent": True}])
		as_user(self.instructor, submit_exam, self.exam)
		as_user(self.admin, approve_exam, self.exam)
		for data in (self.snap(self.s1), report_card_data(self.exam, self.s1)):
			self.assertEqual([s["score"] for s in data["sections"]], [None] * 4)

	def test_monthly_test_without_a_class_says_so(self):
		frappe.db.set_value("LMS Batch", self.batch, "class_level", "")
		with self.assertRaisesRegex(frappe.ValidationError, "class"):
			self.new_exam()

	def test_deleting_a_batch_with_tests_is_explained(self):
		with self.assertRaisesRegex(frappe.LinkExistsError, "has tests"):
			frappe.delete_doc("LMS Batch", self.batch)


class TestEditAndDelete(PublishingTestCase):
	def edit(self, user, title="January test", date="2027-01-12", syllabus="Ch 1-3"):
		return as_user(user, update_exam, self.exam, title, date, syllabus)

	def delete(self, user):
		return as_user(user, delete_exam, self.exam)

	def test_teacher_edits_title_date_and_syllabus(self):
		self.edit(self.instructor, title="  January test ")
		sheet = as_user(self.instructor, get_marks_sheet, self.exam)
		self.assertEqual(
			(sheet["title"], str(sheet["exam_date"]), sheet["syllabus"]),
			("January test", "2027-01-12", "Ch 1-3"),
		)

	def test_title_and_date_are_required(self):
		for title, date in (("  ", "2027-01-12"), ("Jan", "")):
			with self.assertRaises(frappe.ValidationError):
				self.edit(self.instructor, title=title, date=date)

	def test_students_cannot_edit_or_delete(self):
		for user in (self.s1, self.outsider):
			with self.assertRaises(frappe.PermissionError):
				self.edit(user)
			with self.assertRaises(frappe.PermissionError):
				self.delete(user)

	def test_only_an_admin_edits_a_submitted_or_published_test(self):
		self.fill()
		as_user(self.instructor, submit_exam, self.exam)
		with self.assertRaises(frappe.PermissionError):
			self.edit(self.instructor)
		as_user(self.admin, approve_exam, self.exam)
		self.assertFalse(as_user(self.instructor, get_marks_sheet, self.exam)["can_edit_details"])
		with self.assertRaises(frappe.PermissionError):
			self.edit(self.instructor)
		self.edit(self.admin)
		self.assertEqual(self.status(), "Published")

	def test_delete_a_test_without_marks(self):
		# A cell typed and cleared again leaves an empty result behind.
		self.save(self.instructor, [cell(self.s1, "Maths", "5")])
		self.save(self.instructor, [cell(self.s1, "Maths", "")])
		self.assertTrue(as_user(self.instructor, get_marks_sheet, self.exam)["can_delete"])
		self.delete(self.instructor)
		self.assertFalse(frappe.db.exists("LMS Exam", self.exam))
		self.assertEqual(frappe.db.count("LMS Exam Result", {"exam": self.exam}), 0)

	def test_marks_or_absence_block_delete(self):
		for entry in (cell(self.s1, "Maths", "0"), {"member": self.s1, "absent": True}):
			self.exam = self.new_exam()
			self.save(self.instructor, [entry])
			self.assertFalse(as_user(self.instructor, get_marks_sheet, self.exam)["can_delete"])
			with self.assertRaisesRegex(frappe.ValidationError, "marks"):
				self.delete(self.admin)

	def test_published_results_block_delete_even_when_cleared(self):
		self.publish()
		cells = [cell(m, subject, "") for m in (self.s1, self.s2) for subject in SUBJECTS]
		self.save(self.instructor, cells)
		with self.assertRaisesRegex(frappe.ValidationError, "marks"):
			self.delete(self.admin)
