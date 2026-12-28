from datetime import datetime, timedelta
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from rq.timeouts import JobTimeoutException

from gradex_agent import checkin, messaging
from gradex_agent.tests.utils import make_user, setup_settings

OWNER = "gradex-owner@example.com"
STUDENT = "gradex-student@example.com"
NOW = datetime(2030, 1, 13, 18, 0)  # a Sunday
REAL_POST = messaging.post
OPTIONS = ["Very clear", "Mostly clear", "Some parts were unclear", "I could not follow"]


class TestCheckin(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for email in (OWNER, STUDENT):
			make_user(email)

	def setUp(self):
		frappe.db.savepoint("checkin_test")
		self.addCleanup(frappe.db.rollback, save_point="checkin_test")
		# A real commit would keep test data on the site and drop the savepoint.
		self.commit = self.patch_object(frappe.db, "commit")
		self.patch_object(frappe, "log_error")  # error logs are not undone by the rollback
		setup_settings(OWNER, [])
		self.workspace = frappe.get_doc(
			{"doctype": "Raven Workspace", "workspace_name": "gradex-test-ws", "type": "Private"}
		).insert(ignore_permissions=True)
		self.maths = self.channel("gradex-test-10a")
		self.science = self.channel("gradex-test-10b")
		self.configure([(self.maths, "Maths", "Ms Rao"), (self.maths, "Science", "Mr Das")])
		self.told = []
		self.patch_object(messaging, "tell_owner", side_effect=self.told.append)

	def patch_object(self, target, name, **kwargs):
		patcher = patch.object(target, name, **kwargs)
		self.addCleanup(patcher.stop)
		return patcher.start()

	def channel(self, name) -> str:
		return (
			frappe.get_doc(
				{
					"doctype": "Raven Channel",
					"channel_name": name,
					"type": "Private",
					"workspace": self.workspace.name,
				}
			)
			.insert(ignore_permissions=True)
			.name
		)

	def configure(self, rows, enabled=1):
		settings = frappe.get_single("Gradex Settings")
		settings.set(
			"class_subjects",
			[{"channel": c, "subject": s, "teacher_name": t} for c, s, t in rows],
		)
		settings.checkin_enabled = enabled
		settings.save(ignore_permissions=True)

	def messages(self, channel) -> list:
		return frappe.get_all(
			"Raven Message",
			filters={"channel_id": channel, "message_type": ["!=", "System"]},
			fields=["message_type", "poll_id", "text", "is_bot_message", "bot"],
			order_by="creation asc",
		)

	def polls(self, channel) -> list:
		return [frappe.get_doc("Raven Poll", m.poll_id) for m in self.messages(channel) if m.poll_id]

	def test_one_poll_per_subject_and_one_message_per_channel(self):
		checkin.run(NOW)
		messages = self.messages(self.maths)
		self.assertEqual([m.message_type for m in messages], ["Poll", "Poll", "Text"])
		bot = frappe.db.get_value("Raven Bot", messaging.BOT_NAME, "raven_user")
		self.assertEqual({(m.is_bot_message, m.bot) for m in messages}, {(1, bot)})
		polls = self.polls(self.maths)
		self.assertEqual(
			[p.question for p in polls],
			[
				"Maths: how clear was this week's teaching?",
				"Science: how clear was this week's teaching?",
			],
		)
		for poll in polls:
			self.assertEqual(poll.is_anonymous, 1)
			self.assertEqual(poll.is_multi_choice, 0)
			self.assertEqual(poll.end_date, NOW + timedelta(days=3))
			self.assertEqual([o.option for o in poll.options], OPTIONS)
		self.assertEqual(
			messages[-1].text,
			(
				"To tell us more, send a private message to Disha. Disha is Gradex's automated "
				"assistant; the Gradex team reads what you write, with your name. Have a doubt? "
				"Message your teacher: Maths: Ms Rao, Science: Mr Das"
			),
		)
		self.assertTrue(
			frappe.db.exists("Raven Channel Member", {"channel_id": self.maths, "user_id": bot})
		)
		self.assertEqual(self.told, ["Weekly check-in sent: gradex-test-10a."])
		self.assertTrue(self.commit.called)

	def test_subject_without_a_teacher_is_not_listed(self):
		self.configure([(self.maths, "Maths", ""), (self.science, "Science", "Mr Das")])
		checkin.run(NOW)
		self.assertNotIn("Have a doubt?", self.messages(self.maths)[-1].text)
		self.assertIn("Message your teacher: Science: Mr Das", self.messages(self.science)[-1].text)

	def test_second_run_in_a_week_sends_nothing(self):
		checkin.run(NOW)
		checkin.run(NOW)
		self.assertEqual(len(self.messages(self.maths)), 3)
		self.assertEqual(len(self.told), 1)

	def test_next_week_sends_again(self):
		checkin.run(NOW)
		checkin.run(NOW + timedelta(days=7))
		self.assertEqual(len(self.messages(self.maths)), 6)

	def test_a_failed_channel_does_not_stop_the_next_and_can_be_retried(self):
		self.configure([(self.maths, "Maths", "Ms Rao"), (self.science, "Science", "Mr Das")])

		def failing(channel, text):
			if channel == self.maths:
				frappe.throw("nope")
			return REAL_POST(channel, text)

		with patch.object(messaging, "post", side_effect=failing):
			checkin.run(NOW)
		self.assertEqual(self.messages(self.maths), [])
		self.assertEqual(len(self.messages(self.science)), 2)
		self.assertEqual(
			self.told,
			["Weekly check-in sent: gradex-test-10b.\nWeekly check-in failed: gradex-test-10a."],
		)

		checkin.run(NOW)
		self.assertEqual(len(self.messages(self.maths)), 2)
		self.assertEqual(len(self.messages(self.science)), 2)

	def test_a_weekday_retry_belongs_to_the_sunday_before_it(self):
		self.configure([(self.maths, "Maths", "Ms Rao"), (self.science, "Science", "Mr Das")])

		def failing(channel, text):
			if channel == self.maths:
				frappe.throw("nope")
			return REAL_POST(channel, text)

		with patch.object(messaging, "post", side_effect=failing):
			checkin.run(NOW)
		checkin.run(NOW + timedelta(days=1))
		self.assertEqual(len(self.messages(self.maths)), 2)
		self.assertEqual(len(self.messages(self.science)), 2)
		checkin.run(NOW + timedelta(days=6))  # Saturday: still the same check-in
		self.assertEqual(len(self.messages(self.science)), 2)

		checkin.run(NOW + timedelta(days=7))
		self.assertEqual(len(self.messages(self.maths)), 4)
		self.assertEqual(len(self.messages(self.science)), 4)

	def test_repeated_subject_rows_make_one_poll(self):
		self.configure([(self.maths, "Maths", "Ms Rao"), (self.maths, "Maths", "Ms Rao")])
		checkin.run(NOW)
		self.assertEqual(len(self.polls(self.maths)), 1)
		self.assertTrue(
			self.messages(self.maths)[-1].text.endswith("Message your teacher: Maths: Ms Rao")
		)

	def test_job_timeout_is_not_taken_for_a_failed_channel(self):
		with patch.object(messaging, "post", side_effect=JobTimeoutException):
			self.assertRaises(JobTimeoutException, checkin.run, NOW)

	def test_failed_owner_note_is_only_logged(self):
		with patch.object(messaging, "tell_owner", side_effect=frappe.ValidationError):
			checkin.run(NOW)
		self.assertEqual(len(self.messages(self.maths)), 3)

	def test_disabled(self):
		self.configure([(self.maths, "Maths", "Ms Rao")], enabled=0)
		checkin.run(NOW)
		self.assertEqual(self.messages(self.maths), [])
		self.assertEqual(self.told, [])

	def test_results_are_counts_without_voters(self):
		checkin.run(NOW)
		poll = self.polls(self.maths)[0]
		frappe.set_user(STUDENT)
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.get_doc(
			{
				"doctype": "Raven Poll Vote",
				"poll_id": poll.name,
				"user_id": STUDENT,
				"vote_selection": [{"option": poll.options[1].name}],
			}
		).insert(ignore_permissions=True)
		frappe.set_user("Administrator")

		since = frappe.utils.now_datetime() - timedelta(hours=1)
		mine = [r for r in checkin.results(since) if r["channel_name"] == "gradex-test-10a"]
		self.assertCountEqual(
			mine,
			[
				{
					"date": frappe.utils.today(),
					"channel_name": "gradex-test-10a",
					"subject": "Maths",
					"counts": dict(zip(OPTIONS, [0, 1, 0, 0], strict=True)),
				},
				{
					"date": frappe.utils.today(),
					"channel_name": "gradex-test-10a",
					"subject": "Science",
					"counts": dict.fromkeys(OPTIONS, 0),
				},
			],
		)
		self.assertNotIn(STUDENT, frappe.as_json(mine))
		self.assertEqual(checkin.results(frappe.utils.now_datetime() + timedelta(hours=1)), [])
