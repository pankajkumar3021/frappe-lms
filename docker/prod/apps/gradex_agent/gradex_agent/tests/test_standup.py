from datetime import datetime, timedelta
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from rq.timeouts import JobTimeoutException

from gradex_agent import messaging, progress, standup
from gradex_agent.tests.utils import make_user, setup_settings
from gradex_agent.trello import Card, TrelloError

OWNER = "gradex-owner@example.com"
ASHA = "gradex-asha@example.com"
RAVI = "gradex-ravi@example.com"
NOW = datetime(2030, 1, 15, 9, 0)
DAY = timedelta(days=1)
REAL_DM = messaging.dm
REAL_OBSERVE = progress.observe


def card(card_id, name=None, members=("masha",), due=NOW + 10 * DAY, done=False, backlog=False) -> Card:
	return Card(
		id=card_id,
		name=name or card_id,
		url=f"https://trello.com/c/{card_id}",
		list_name="Doing",
		member_ids=list(members),
		due=due,
		done=done,
		backlog=backlog,
	)


class TestStandup(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for email in (OWNER, ASHA, RAVI):
			make_user(email)

	def setUp(self):
		frappe.db.savepoint("standup_test")
		self.addCleanup(frappe.db.rollback, save_point="standup_test")
		# A real commit would keep test data on the site and drop the savepoint.
		patcher = patch.object(frappe.db, "commit")
		self.commit = patcher.start()
		self.addCleanup(patcher.stop)
		self.patch("frappe.log_error", None)  # error logs are not undone by the rollback
		setup_settings(OWNER, [ASHA, RAVI])
		settings = frappe.get_single("Gradex Settings")
		settings.team[0].trello_member_id = "masha"
		settings.team[1].trello_member_id = "mravi"
		settings.standup_enabled = 1
		settings.disha_member_id = "mdisha"
		settings.save(ignore_permissions=True)

		self.sent = []
		self.failing = set()
		self.cards = []
		self.activity = {}  # card id -> datetime, member id -> datetime, or an exception
		self.read = []
		self.open_cards = self.patch("gradex_agent.trello.open_cards", lambda: self.cards)
		self.checklists = {}  # card id -> Trello checklists
		self.board_checklists = self.patch("gradex_agent.trello.board_checklists", lambda: self.checklists)
		self.patch("gradex_agent.trello.human_activity", self.fake_activity)
		self.dm = self.patch("gradex_agent.messaging.dm", self.fake_dm)

	def patch(self, target, side_effect):
		patcher = patch(target, side_effect=side_effect)
		self.addCleanup(patcher.stop)
		return patcher.start()

	def fake_activity(self, card_id):
		value = self.activity.get(card_id, NOW)
		self.read.append(card_id)
		if isinstance(value, Exception):
			raise value
		return value if isinstance(value, dict) else {"mother": value}

	def fake_dm(self, user, text):
		if user in self.failing:
			frappe.throw("nope")
		self.sent.append((user, text))
		return "message"

	def to(self, user) -> list[str]:
		return [text for recipient, text in self.sent if recipient == user]

	def state(self, card_id):
		return frappe.get_doc("Gradex Card State", card_id)

	def test_each_member_gets_only_their_own_cards_overdue_first(self):
		self.cards = [
			card("undated", "Undated", due=None),
			card("later", "Later", due=datetime(2030, 1, 20, 17, 0)),
			card("late", "Late", due=datetime(2030, 1, 5, 17, 0)),
			card("ravis", "Ravis", members=["mravi"]),
		]
		standup.run(NOW)
		self.assertEqual(
			self.to(ASHA),
			[
				"Good morning. Your tasks today:\n"
				"- Late - due 05 Jan (OVERDUE)\n"
				"- Later - due 20 Jan\n"
				"- Undated - no due date\n"
				"Do you need any help? Just reply here."
			],
		)
		self.assertIn("Ravis", self.to(RAVI)[0])
		self.assertNotIn("Late", self.to(RAVI)[0])

	def test_reminder_names_the_next_unticked_item(self):
		def item(name, pos, state="incomplete"):
			return {"name": name, "pos": pos, "state": state}

		self.cards = [card("a", "Clean-up"), card("b", "All ticked"), card("c", "No list")]
		self.checklists = {
			"a": [
				{"pos": 2, "checkItems": [item("Later list", 1)]},
				{"pos": 1, "checkItems": [item("Third", 30), item("Done one", 10, "complete"), item("Second\nstep", 20)]},
			],
			"b": [{"pos": 1, "checkItems": [item("Finished", 1, "complete")]}],
		}

		standup.run(NOW)

		lines = self.to(ASHA)[0].splitlines()
		self.assertIn("next: Second step", next(line for line in lines if "Clean-up" in line))
		self.assertNotIn("next:", next(line for line in lines if "All ticked" in line))
		self.assertNotIn("next:", next(line for line in lines if "No list" in line))

	def test_reminders_still_go_out_without_checklists(self):
		self.cards = [card("a", "Clean-up")]
		self.board_checklists.side_effect = TrelloError("down")

		standup.run(NOW)

		self.assertIn("Clean-up", self.to(ASHA)[0])

	def test_shared_card_is_in_both_messages(self):
		self.cards = [card("shared", members=["masha", "mravi"])]
		standup.run(NOW)
		self.assertIn("shared", self.to(ASHA)[0])
		self.assertIn("shared", self.to(RAVI)[0])

	def test_done_cards_appear_nowhere(self):
		self.cards = [card("finished", due=NOW - 5 * DAY, done=True)]
		standup.run(NOW)
		self.assertEqual(self.sent, [])

	def test_member_without_open_cards_gets_nothing(self):
		self.cards = [card("mine")]
		standup.run(NOW)
		self.assertEqual([user for user, _ in self.sent], [ASHA])

	def test_owner_hears_of_unassigned_cards(self):
		self.cards = [card("orphan", "Orphan", members=[])]
		standup.run(NOW)
		self.assertEqual(
			self.to(OWNER),
			["Cards not progressing:\n- Orphan (no one): no assignee https://trello.com/c/orphan"],
		)

	def test_an_unlisted_member_is_reported_once_not_per_card(self):
		self.cards = [card(f"g{i}", f"Guest {i}", members=["masha", "mstranger"]) for i in range(5)]
		self.cards.append(card("old", "Old", members=["mgone"], done=True))
		standup.run(NOW)
		self.assertEqual(
			self.to(OWNER),
			[
				"Not on the team list, so they get no reminders:\n"
				"- Trello member mstranger, on: Guest 0, Guest 1, Guest 2 and 2 more"
			],
		)
		self.cards.append(card("new", "New", members=["mstranger"]))
		standup.run(NOW + DAY)
		self.assertEqual(len(self.to(OWNER)), 1)
		self.cards.append(card("other", "Other", members=["mother"]))
		standup.run(NOW + 2 * DAY)
		self.assertIn("- Trello member mother, on: Other", self.to(OWNER)[1])
		self.assertNotIn("mstranger", self.to(OWNER)[1])
		self.activity = {c.id: NOW + 3 * DAY for c in self.cards}
		standup.run(NOW + 3 * DAY)
		self.assertIn("mstranger", self.to(OWNER)[2])

	def test_an_unlisted_member_is_reported_again_if_the_message_failed(self):
		self.failing = {OWNER}
		self.cards = [card("g", members=["mstranger"])]
		standup.run(NOW)
		self.failing = set()
		standup.run(NOW)
		self.assertIn("mstranger", self.to(OWNER)[0])

	def test_backlog_cards_are_in_reminders_but_not_reported(self):
		self.cards = [
			card("idea", "Idea", due=None, backlog=True),
			card("loose", "Loose", members=[], due=None, backlog=True),
			card("late", "Late", due=NOW - DAY, backlog=True),
		]
		self.activity = {c.id: NOW - 30 * DAY for c in self.cards}
		standup.run(NOW)
		self.assertIn("- Idea - no due date", self.to(ASHA)[0])
		self.assertEqual(
			self.to(OWNER), ["Cards not progressing:\n- Late (gradex-asha): overdue https://trello.com/c/late"]
		)

	def test_owner_message_uses_the_same_order_as_the_reminder(self):
		self.cards = [card("b", due=NOW - DAY), card("undated", due=None), card("a", due=NOW - 2 * DAY)]
		standup.run(NOW)
		for text in (self.to(ASHA)[0], self.to(OWNER)[0]):
			self.assertEqual(sorted(["- a ", "- b ", "- undated "], key=text.index), ["- a ", "- b ", "- undated "])

	def test_an_assignees_own_trello_activity_ends_a_block(self):
		for card_id, who in (("freed", "masha"), ("stuck", "mravi")):
			frappe.get_doc(
				{
					"doctype": "Gradex Card State",
					"card_id": card_id,
					"blocked_reason": "no syllabus",
					"blocked_at": NOW - DAY,
					"blocked_members": "masha",
				}
			).insert(ignore_permissions=True)
			self.activity[card_id] = {who: NOW - timedelta(hours=1)}
		self.cards = [card("freed"), card("stuck", members=["masha", "mdisha"])]
		standup.run(NOW)
		self.assertNotIn("freed", self.to(OWNER)[0])
		self.assertIn("- stuck (gradex-asha): blocked (no syllabus)", self.to(OWNER)[0])
		self.assertFalse(self.state("freed").blocked_reason)

	def test_stops_asking_trello_after_three_failures_in_a_row(self):
		self.cards = [card(f"c{i}", due=NOW + (10 + i) * DAY) for i in range(8)]
		self.cards.append(card("late", due=NOW + 30 * DAY, members=[]))
		error = TrelloError("timeout")
		self.activity = {"c0": error, "c1": error, "c3": error, "c4": error, "c5": error}
		standup.run(NOW)
		self.assertEqual(self.read, ["c0", "c1", "c2", "c3", "c4", "c5"])
		[text] = self.to(OWNER)
		# Everything that needs no activity is still reported.
		self.assertIn("- late (no one): no assignee", text)
		self.assertIn("Trello stopped answering", text)
		for name in ("c0", "c5", "c6", "c7", "late"):
			self.assertIn(name, text.split("Trello stopped answering")[1])
		self.assertNotIn("c2", text)

	def test_stops_asking_trello_when_it_takes_too_long(self):
		self.cards = [card(f"c{i}") for i in range(4)]
		self.patch("gradex_agent.standup.monotonic", iter([0, 10, 100, 200, 300]).__next__)
		standup.run(NOW)
		self.assertEqual(self.read, ["c0", "c1"])
		self.assertIn("Trello stopped answering", self.to(OWNER)[0])

	def test_disha_is_not_an_assignee(self):
		self.cards = [card("helped", members=["masha", "mdisha"]), card("alone", members=["mdisha"])]
		standup.run(NOW)
		[text] = self.to(OWNER)
		self.assertNotIn("helped", text)
		self.assertIn("- alone (no one): no assignee ", text)

	def test_owner_line_gives_every_reason(self):
		frappe.get_doc(
			{"doctype": "Gradex Card State", "card_id": "stuck", "blocked_reason": "no\nsyllabus"}
		).insert(ignore_permissions=True)
		self.cards = [card("stuck", due=NOW - DAY)]
		self.activity["stuck"] = NOW - 3 * DAY
		standup.run(NOW)
		self.assertIn(
			"- stuck (gradex-asha): overdue, no recent progress, blocked (no syllabus) ",
			self.to(OWNER)[0],
		)

	def test_no_stalled_cards_no_owner_message(self):
		self.cards = [card("fine")]
		standup.run(NOW)
		self.assertEqual(self.to(OWNER), [])
		self.assertEqual(self.state("fine").last_progress_at, NOW)

	def test_twice_a_day_sends_once(self):
		self.cards = [card("late", due=NOW - DAY)]
		standup.run(NOW)
		standup.run(NOW + timedelta(hours=1))
		self.assertEqual(sorted(user for user, _ in self.sent), [ASHA, OWNER])

	def test_twice_a_day_with_real_messages(self):
		self.dm.side_effect = REAL_DM
		self.cards = [card("late", due=NOW - DAY)]
		before = frappe.db.count("Raven Message")
		standup.run(NOW)
		standup.run(NOW)
		self.assertEqual(frappe.db.count("Raven Message") - before, 2)

	def test_reported_card_is_repeated_after_3_days_or_a_change(self):
		self.cards = [card("late", due=NOW - DAY)]
		standup.run(NOW)
		self.assertEqual(self.state("late").reported_signature, "overdue")
		self.assertEqual(self.state("late").reported_at, NOW)
		standup.run(NOW + DAY)
		self.assertEqual(len(self.to(OWNER)), 1)
		self.activity["late"] = NOW + 3 * DAY
		standup.run(NOW + 3 * DAY)
		self.assertEqual(len(self.to(OWNER)), 2)

	def test_recovered_card_is_no_longer_marked_reported(self):
		self.cards = [card("late", due=None)]
		standup.run(NOW)
		self.cards = [card("late")]
		standup.run(NOW + DAY)
		state = self.state("late")
		self.assertFalse(state.reported_signature)
		self.assertIsNone(state.reported_at)

	def test_trello_down(self):
		self.open_cards.side_effect = TrelloError("boom")
		standup.run(NOW)
		standup.run(NOW)
		self.assertEqual(self.sent, [(OWNER, "I couldn't read Trello today.")])

	def test_one_failed_message_does_not_stop_the_others(self):
		self.failing = {ASHA}
		self.cards = [card("a"), card("r", members=["mravi"])]
		standup.run(NOW)
		self.assertEqual(len(self.to(RAVI)), 1)
		self.assertEqual(self.to(OWNER), ["I couldn't send today's reminder to: gradex-asha"])

	def test_failed_message_is_retried_on_the_next_run(self):
		self.failing = {ASHA}
		self.cards = [card("a")]
		standup.run(NOW)
		self.failing = set()
		standup.run(NOW)
		self.assertEqual(len(self.to(ASHA)), 1)

	def test_unsent_owner_message_marks_nothing_and_is_retried(self):
		self.failing = {OWNER}
		self.cards = [card("late", due=NOW - DAY)]
		standup.run(NOW)
		self.assertEqual(len(self.to(ASHA)), 1)
		state = self.state("late")
		self.assertEqual(state.original_due, NOW - DAY)
		self.assertFalse(state.reported_signature)
		self.assertIsNone(state.reported_at)
		self.failing = set()
		standup.run(NOW)
		self.assertIn("late", self.to(OWNER)[0])
		self.assertEqual(self.state("late").reported_signature, "overdue")

	def test_failed_activity_lookup_is_not_idleness(self):
		frappe.get_doc(
			{"doctype": "Gradex Card State", "card_id": "unknown", "last_progress_at": NOW - 30 * DAY}
		).insert(ignore_permissions=True)
		self.activity = {"unknown": TrelloError("boom"), "quiet": NOW - 30 * DAY}
		self.cards = [card("unknown"), card("quiet")]
		standup.run(NOW)
		self.assertEqual(
			self.to(OWNER),
			[
				"Cards not progressing:\n"
				"- quiet (gradex-asha): no recent progress https://trello.com/c/quiet\n"
				"I couldn't check recent activity on: unknown"
			],
		)
		self.assertEqual(len(self.to(ASHA)), 1)

	def test_failed_activity_lookup_keeps_what_was_reported(self):
		self.cards = [card("late", due=NOW - DAY)]
		self.activity["late"] = NOW - 30 * DAY
		standup.run(NOW)
		self.activity["late"] = TrelloError("boom")
		standup.run(NOW + DAY)
		self.assertEqual(self.state("late").reported_signature, "idle,overdue")
		self.assertNotIn("Cards not progressing", self.to(OWNER)[1])
		self.activity["late"] = NOW - 30 * DAY
		standup.run(NOW + 2 * DAY)
		self.assertEqual(len(self.to(OWNER)), 2)
		self.activity["late"] = TrelloError("boom")
		standup.run(NOW + 3 * DAY)
		# The repeat still happens, without the idleness that could not be verified.
		self.assertIn("- late (gradex-asha): overdue https", self.to(OWNER)[2])
		self.assertEqual(self.state("late").reported_signature, "idle,overdue")
		self.assertEqual(self.state("late").reported_at, NOW + 3 * DAY)

	def test_unverified_idleness_alone_is_not_repeated(self):
		self.cards = [card("quiet")]
		self.activity["quiet"] = NOW - 30 * DAY
		standup.run(NOW)
		self.activity["quiet"] = TrelloError("boom")
		standup.run(NOW + 3 * DAY)
		self.assertEqual(self.to(OWNER)[1], "I couldn't check recent activity on: quiet")
		self.assertEqual(self.state("quiet").reported_signature, "idle")

	def test_each_send_and_card_is_committed(self):
		events = []

		def dm(user, text):
			events.append(user)
			return self.fake_dm(user, text)

		def commit():
			marked = frappe.db.get_value("Gradex Card State", "late", "reported_signature")
			events.append(f"commit {marked or ''}".strip())

		self.dm.side_effect = dm
		self.commit.side_effect = commit
		self.cards = [card("late", due=NOW - DAY), card("r", members=["mravi"])]
		standup.run(NOW)
		self.assertEqual(
			events, [ASHA, "commit", RAVI, "commit", "commit", "commit", OWNER, "commit overdue"]
		)

	def test_one_bad_card_does_not_stop_the_rest(self):
		def observe(card, state, activity, now):
			if card.id == "bad":
				raise ValueError("bad card")
			REAL_OBSERVE(card, state, activity, now)

		self.patch("gradex_agent.progress.observe", observe)
		self.cards = [card("bad"), card("late", due=NOW - DAY)]
		standup.run(NOW)
		self.assertEqual(len(self.to(ASHA)), 1)
		self.assertTrue(frappe.db.exists("Gradex Send Log", f"standup:{NOW.date()}:{ASHA}"))
		[text] = self.to(OWNER)
		self.assertIn("- late (gradex-asha): overdue ", text)
		self.assertIn("I couldn't check recent activity on: bad", text)
		self.assertFalse(frappe.db.exists("Gradex Card State", "bad"))
		self.assertEqual(self.state("late").reported_signature, "overdue")

	def test_job_timeout_is_not_taken_for_a_failed_send(self):
		self.dm.side_effect = JobTimeoutException("too slow")
		self.cards = [card("a")]
		self.assertRaises(JobTimeoutException, standup.run, NOW)

	def test_job_timeout_is_not_taken_for_a_bad_card(self):
		self.activity["a"] = JobTimeoutException("too slow")
		self.cards = [card("a")]
		self.assertRaises(JobTimeoutException, standup.run, NOW)
		self.assertEqual(self.to(OWNER), [])

	def test_disabled_sends_nothing(self):
		frappe.db.set_single_value("Gradex Settings", "standup_enabled", 0)
		self.cards = [card("late", due=NOW - DAY)]
		standup.run(NOW)
		self.assertEqual(self.sent, [])
		self.open_cards.assert_not_called()

	def test_scheduled_at_9(self):
		self.assertIn(
			"gradex_agent.standup.run",
			frappe.get_hooks("scheduler_events", app_name="gradex_agent")["cron"]["0 9 * * *"],
		)
