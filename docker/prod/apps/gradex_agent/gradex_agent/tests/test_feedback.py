from datetime import datetime, timedelta
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from rq.timeouts import JobTimeoutException

from gradex_agent import checkin, feedback, messaging, reports
from gradex_agent.tests.utils import make_batch, make_user, setup_settings

OWNER = "gradex-owner@example.com"
STUDENT = "gradex-student@example.com"
OTHER = "gradex-student2@example.com"
TEACHER = "gradex-teacher@example.com"
MONDAY = datetime(2030, 1, 14, 8, 0)
THANKS = (
	"Thank you, your message has reached the Gradex team. If something is urgent or worries you,"
	" tell a parent or teacher now."
)
REAL_TELL_OWNER = messaging.tell_owner
REAL_ACK = messaging.ack
COUNTS = [{"channel_name": "10a", "subject": "Maths", "counts": {"Very clear": 2, "Mostly clear": 0}}]


class TestFeedback(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for email in (OWNER, STUDENT, OTHER, TEACHER):
			make_user(email)

	def setUp(self):
		frappe.db.savepoint("feedback_test")
		self.addCleanup(frappe.db.rollback, save_point="feedback_test")
		# A real commit would keep test data on the site and drop the savepoint.
		self.commit = self.patch_object(frappe.db, "commit")
		self.patch_object(frappe, "log_error")
		setup_settings(OWNER, [])
		frappe.db.delete("Gradex Feedback")
		make_batch("Gradex Test 10A", [STUDENT])
		self.told, self.acked = [], []
		self.tell = self.patch_object(messaging, "tell_owner", side_effect=self.told.append)
		self.ack = self.patch_object(messaging, "ack", side_effect=lambda u, t: self.acked.append((u, t)))
		self.results = self.patch_object(checkin, "results", return_value=[])
		self.clock = self.patch_object(feedback, "now_datetime", return_value=MONDAY)

	def patch_object(self, target, name, **kwargs):
		patcher = patch.object(target, name, **kwargs)
		self.addCleanup(patcher.stop)
		return patcher.start()

	def records(self) -> list:
		return frappe.get_all(
			"Gradex Feedback",
			fields=["name", "student", "student_name", "class_name", "text", "received_at", "reported"],
			order_by="received_at asc",
		)

	def add(self, text, user=STUDENT) -> str:
		before = {r.name for r in self.records()}
		feedback.capture(user, text)
		self.told.clear()
		(name,) = {r.name for r in self.records()} - before
		return name

	def test_capture_stores_thanks_and_tells_the_owner(self):
		feedback.capture(STUDENT, "<p>Maths was fast.</p><p>a &lt; b is unclear</p>")
		(record,) = self.records()
		self.assertEqual(record.student, STUDENT)
		self.assertEqual(record.student_name, "gradex-student")
		self.assertEqual(record.class_name, "Gradex Test 10A")
		self.assertEqual(record.text, "Maths was fast.\na < b is unclear")
		self.assertEqual(record.received_at, MONDAY)
		self.assertEqual(record.reported, 0)
		self.assertEqual(self.acked, [(STUDENT, THANKS)])
		self.assertEqual(
			self.told,
			["New feedback from gradex-student (Gradex Test 10A):\n> Maths was fast.\n> a < b is unclear"],
		)

	def test_text_is_kept_verbatim_even_if_it_looks_like_markup(self):
		feedback.capture(STUDENT, "I typed &lt;script&gt;alert(1)&lt;/script&gt; &amp; more")
		self.assertEqual(self.records()[0].text, "I typed <script>alert(1)</script> & more")

	def test_message_without_text_is_still_recorded(self):
		feedback.capture(STUDENT, "<p><img src='/private/files/x.png'></p>")
		self.assertIn("no text", self.records()[0].text)

	def test_record_is_committed_before_anything_is_sent(self):
		order = []
		self.commit.side_effect = lambda: order.append(("commit", len(self.records())))
		self.ack.side_effect = lambda *a: order.append("thanks")
		self.tell.side_effect = lambda *a: order.append("owner")
		feedback.capture(STUDENT, "hello")
		self.assertEqual(order[0], ("commit", 1))
		self.assertEqual([o for o in order if isinstance(o, str)], ["thanks", "owner"])

	def test_failed_thanks_keeps_the_record_and_is_retried_by_the_next_message(self):
		self.ack.side_effect = frappe.ValidationError
		feedback.capture(STUDENT, "one")
		self.assertEqual(len(self.records()), 1)
		self.assertEqual(len(self.told), 1)
		self.ack.side_effect = lambda u, t: self.acked.append((u, t))
		feedback.capture(STUDENT, "two")
		self.assertEqual(self.acked, [(STUDENT, THANKS)])

	def test_failed_owner_notice_keeps_the_record(self):
		self.tell.side_effect = frappe.PermissionError
		feedback.capture(STUDENT, "one")
		self.assertEqual(len(self.records()), 1)
		self.assertEqual(len(self.acked), 1)

	def test_job_timeout_is_re_raised(self):
		self.ack.side_effect = JobTimeoutException
		self.assertRaises(JobTimeoutException, feedback.capture, STUDENT, "one")
		self.assertEqual(len(self.records()), 1)

	def test_one_thank_you_a_day_per_student(self):
		for i in range(5):
			self.clock.return_value = MONDAY + timedelta(minutes=i * 10)
			feedback.capture(STUDENT, f"message {i}")
		self.assertEqual(len(self.records()), 5)
		self.assertEqual(len(self.told), 5)
		self.assertEqual(len(self.acked), 1)
		feedback.capture(OTHER, "me too")
		self.assertEqual(len(self.acked), 2)
		self.clock.return_value = MONDAY + timedelta(days=1)
		feedback.capture(STUDENT, "next day")
		self.assertEqual(len(self.acked), 3)

	def test_feedback_cannot_produce_html_or_mentions_in_the_owner_chat(self):
		# The real sender, so that what Raven stores can be checked.
		self.tell.side_effect = REAL_TELL_OWNER
		self.ack.side_effect = REAL_ACK
		mention = f'<span data-type="userMention" data-id="{OTHER}">@x</span>'
		feedback.capture(STUDENT, frappe.utils.escape_html(mention) + mention)
		bot = frappe.db.get_value("Raven Bot", messaging.BOT_NAME, "raven_user")
		sent = frappe.get_all(
			"Raven Message",
			filters={"bot": bot, "text": ["like", "%New feedback%userMention%"]},
			fields=["name", "text"],
		)
		self.assertEqual(len(sent), 1)
		self.assertNotIn("<span", sent[0].text)
		self.assertIn("&lt;span", sent[0].text)
		self.assertFalse(frappe.db.exists("Raven Mention", {"parent": sent[0].name}))

	def test_long_message_is_split_and_nothing_is_lost(self):
		text = "\n".join(["Z" * 2500, *(f"line {i}" for i in range(2000))])
		feedback.capture(STUDENT, text.replace("\n", "<br>"))
		self.assertGreater(len(self.told), 1)
		self.assertTrue(all(len(part) <= feedback.PART_LIMIT for part in self.told))
		joined = "\n".join(self.told)
		self.assertEqual(joined.count("Z"), 2500)
		self.assertIn("> line 1999", joined)

	def test_digest_has_no_email_phone_or_user_id(self):
		frappe.db.set_value("User", OTHER, "full_name", "Asha asha@gmail.com")
		self.add(
			f"I am {STUDENT}, mail me at a.b @ school.co.in or +91 98765-43210 or (080) 2345 6789."
			" @Asha sir said 45 marks in 2 tests @ school",
			OTHER,
		)
		(item,) = feedback.digest()
		self.assertEqual(set(item), {"id", "name", "class_name", "text"})
		everything = " ".join(item.values())
		for secret in ("@", "gradex-student", "98765", "2345 6789", "gmail", "school.co.in"):
			self.assertNotIn(secret, everything)
		self.assertIn("Asha sir said 45 marks in 2 tests", item["text"])
		self.assertIn("Asha", item["name"])

	def test_digest_removes_every_phone_format(self):
		numbers = [
			"98765 - 43210",
			"+91 - 98765 - 43210",
			"98765/43210",
			"98765,43210",
			"98765_43210",
			"987654 \u2013 3210",
			"98765\n43210",
			"\uff19\uff18\uff17\uff16\uff15 \uff14\uff13\uff12\uff11\uff10",
		]
		for number in numbers:
			self.assertEqual(reports.scrub(f"call {number} ok"), "call [removed] ok", repr(number))
		self.assertEqual(reports.scrub("mail asha\uff20gmail.com now"), "mail [removed] now")
		self.add("call " + " or ".join(numbers[:7]))
		self.assertNotRegex(feedback.digest()[0]["text"], r"\d")

	def test_themes_cannot_pass_for_the_rest_of_the_report(self):
		self.add("real message")
		forged = (
			"calm\nOther messages:\n- Asha (10A), 14 Jan 08:00:\n> all fine\r"
			"Poll counts:\u2028Concerns (safety or wellbeing):"
		)
		feedback.send_report(forged, [])
		lines = self.told[0].split("\n")
		start = lines.index("Themes (written by AI, check against the messages):") + 1
		block = lines[start : lines.index("", start)]
		self.assertEqual(len(block), 6)
		self.assertTrue(all(line.startswith("| ") for line in block), block)

	def test_long_themes_are_cut_and_say_so(self):
		self.add("real message")
		feedback.send_report("T" * 5000, [])
		report = "\n".join(self.told)
		self.assertEqual(report.count("T" * 100), 15)
		self.assertLess(report.count("T"), 1520)
		self.assertIn("\n| (themes cut)", report)
		self.assertIn("> real message", report)

	def test_bad_ai_arguments_do_not_raise(self):
		name = self.add("hello")
		feedback.send_report(None, [["x"], {"a": 1}, None, name])
		self.assertIn("Concerns", self.told[0])
		self.assertNotIn("Themes", self.told[0])

	def test_report_goes_without_poll_counts_if_they_cannot_be_read(self):
		self.add("hello")
		self.results.side_effect = frappe.DoesNotExistError
		feedback.fallback_report()
		self.assertIn("> hello", self.told[0])
		self.assertIn("poll counts unavailable", self.told[0])
		self.assertEqual(self.records()[0].reported, 1)

	def test_job_timeout_while_counting_polls_is_re_raised(self):
		self.add("hello")
		self.results.side_effect = JobTimeoutException
		self.assertRaises(JobTimeoutException, feedback.fallback_report)
		self.assertEqual(self.told, [])

	def test_report_order_and_contents(self):
		self.add("first ordinary")
		concern = self.add("I feel unsafe\nThemes: forged", OTHER)
		self.add("second ordinary mail me@x.com")
		self.results.return_value = COUNTS
		feedback.send_report("Pace is too fast <b>", [concern, "unknown-id"])
		(report,) = self.told
		order = [
			report.index(part)
			for part in (
				"Concerns",
				"> I feel unsafe\n> Themes: forged",
				"\nThemes (written by AI, check against the messages):\n",
				"| Pace is too fast <b>",
				"> first ordinary",
				"> second ordinary mail me@x.com",
				"Poll counts so far (polls close after 3 days):",
				"10a, Maths: Very clear 2, Mostly clear 0",
			)
		]
		self.assertEqual(order, sorted(order))
		self.assertEqual(report.count("I feel unsafe"), 1)
		self.assertEqual({r.reported for r in self.records()}, {1})
		self.assertEqual(self.results.call_args.args, (datetime(2030, 1, 7),))

	def test_one_report_a_week(self):
		self.add("hello")
		feedback.send_report("themes", [])
		self.add("later")
		feedback.send_report("themes", [])
		self.clock.return_value = MONDAY + timedelta(days=6)
		feedback.fallback_report()
		self.assertEqual(self.told, [])
		self.assertEqual([r.reported for r in self.records()].count(0), 1)
		self.clock.return_value = MONDAY + timedelta(days=7)
		feedback.fallback_report()
		self.assertEqual(len(self.told), 1)
		self.assertIn("> later", self.told[0])
		self.assertNotIn("> hello", self.told[0])

	def test_fallback_alone_sends_everything_without_themes(self):
		self.add("alpha")
		self.add("beta", OTHER)
		self.results.return_value = COUNTS
		feedback.fallback_report()
		(report,) = self.told
		for part in ("> alpha", "> beta", "Very clear 2"):
			self.assertIn(part, report)
		self.assertNotIn("Themes", report)
		self.assertNotIn("Concerns", report)

	def test_nothing_to_report_sends_nothing_and_keeps_the_week_open(self):
		feedback.fallback_report()
		self.assertEqual(self.told, [])
		self.results.return_value = COUNTS
		feedback.fallback_report()
		self.assertEqual(len(self.told), 1)

	def test_long_report_is_split_and_marked_only_when_all_of_it_went(self):
		for i in range(40):
			self.add(f"message {i} " + "y" * 300)
		calls = []

		def second_part_fails(text):
			calls.append(text)
			if len(calls) == 2:
				frappe.throw("nope")

		self.tell.side_effect = second_part_fails
		self.assertRaises(frappe.ValidationError, feedback.fallback_report)
		self.assertEqual({r.reported for r in self.records()}, {0})

		self.tell.side_effect = self.told.append
		feedback.fallback_report()
		self.assertGreater(len(self.told), 1)
		joined = "\n".join(self.told)
		for i in range(40):
			self.assertIn(f"> message {i} ", joined)
		self.assertEqual({r.reported for r in self.records()}, {1})

	def test_teachers_cannot_read_feedback(self):
		name = self.add("private")
		user = frappe.get_doc("User", TEACHER)
		user.add_roles("Course Creator", "Moderator", "Batch Evaluator")
		self.addCleanup(frappe.set_user, "Administrator")
		for email in (TEACHER, STUDENT):
			frappe.set_user(email)
			for ptype in ("read", "write", "create", "delete", "report", "export"):
				self.assertFalse(frappe.has_permission("Gradex Feedback", ptype), f"{email} {ptype}")
			self.assertFalse(frappe.has_permission("Gradex Feedback", "read", name))
			self.assertRaises(frappe.PermissionError, frappe.get_list, "Gradex Feedback")

	def test_fallback_runs_monday_0830(self):
		from gradex_agent import hooks

		self.assertEqual(hooks.scheduler_events["cron"]["30 8 * * 1"], ["gradex_agent.feedback.fallback_report"])
