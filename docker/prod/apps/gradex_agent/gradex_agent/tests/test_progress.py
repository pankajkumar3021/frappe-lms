from datetime import datetime, timedelta
from types import SimpleNamespace

import frappe
from frappe.tests import IntegrationTestCase

from gradex_agent import progress
from gradex_agent.trello import Card

NOW = datetime(2026, 12, 15, 9, 0)


def make_card(due=NOW + timedelta(days=10), member_ids=("m1",), done=False, backlog=False) -> Card:
	return Card(
		id="c1",
		name="Card",
		url="https://trello.com/c/c1",
		list_name="Doing",
		member_ids=list(member_ids),
		due=due,
		done=done,
		backlog=backlog,
	)


def make_state(**values) -> SimpleNamespace:
	fields = (
		"original_due",
		"last_due",
		"last_progress_at",
		"blocked_reason",
		"blocked_at",
		"blocked_members",
		"reported_signature",
		"reported_at",
	)
	return SimpleNamespace(**{**dict.fromkeys(fields), "due_moves": 0, **values})


class TestProgress(IntegrationTestCase):
	def reasons(self, card, state):
		return progress.stall_reasons(card, state, NOW)

	def test_healthy_card_has_no_reasons(self):
		card = make_card()
		state = make_state()
		progress.observe(card, state, {"m1": NOW}, NOW)
		self.assertEqual(self.reasons(card, state), [])

	def test_moving_the_date_does_not_hide_overdue(self):
		state = make_state(original_due=NOW - timedelta(days=1))
		card = make_card(due=NOW + timedelta(days=10))
		self.assertIn("overdue", self.reasons(card, state))

	def test_a_missed_earlier_date_is_overdue(self):
		state = make_state(original_due=NOW + timedelta(days=5))
		card = make_card(due=NOW - timedelta(days=1))
		self.assertIn("overdue", self.reasons(card, state))

	def test_overdue_once_the_original_due_time_passes(self):
		card = make_card(due=NOW)
		self.assertNotIn("overdue", self.reasons(card, make_state(original_due=NOW)))
		state = make_state(original_due=NOW - timedelta(minutes=1))
		self.assertIn("overdue", self.reasons(card, state))

	def test_due_within_3_days_is_idle_after_2_days_of_silence(self):
		card = make_card(due=NOW + timedelta(days=3))
		quiet = make_state(last_progress_at=NOW - timedelta(days=2))
		self.assertIn("idle", self.reasons(card, quiet))
		recent = make_state(last_progress_at=NOW - timedelta(days=2) + timedelta(minutes=1))
		self.assertNotIn("idle", self.reasons(card, recent))

	def test_other_cards_are_idle_after_7_days_of_silence(self):
		for due in (NOW + timedelta(days=3, minutes=1), None):
			card = make_card(due=due)
			quiet = make_state(last_progress_at=NOW - timedelta(days=7))
			self.assertIn("idle", self.reasons(card, quiet))
			recent = make_state(last_progress_at=NOW - timedelta(days=7) + timedelta(minutes=1))
			self.assertNotIn("idle", self.reasons(card, recent))

	def test_two_date_moves_are_moved_twice(self):
		state = make_state()
		for days in (10, 11):
			progress.observe(make_card(due=NOW + timedelta(days=days)), state, {"m9": NOW}, NOW)
		self.assertNotIn("moved_twice", self.reasons(make_card(), state))
		progress.observe(make_card(due=NOW + timedelta(days=12)), state, {"m9": NOW}, NOW)
		self.assertEqual(state.due_moves, 2)
		self.assertIn("moved_twice", self.reasons(make_card(), state))

	def test_first_sight_of_a_card_is_not_a_move(self):
		state = make_state()
		due = NOW + timedelta(days=5)
		progress.observe(make_card(due=due), state, None, NOW)
		self.assertEqual((state.original_due, state.last_due, state.due_moves), (due, due, 0))

	def test_setting_a_first_due_date_is_not_a_move(self):
		state = make_state()
		due = NOW + timedelta(days=5)
		progress.observe(make_card(due=None), state, None, NOW)
		progress.observe(make_card(due=due), state, None, NOW)
		self.assertEqual((state.original_due, state.due_moves), (due, 0))

	def test_removing_and_resetting_the_date_is_a_move(self):
		state = make_state()
		due = NOW + timedelta(days=5)
		for new in (due, None, due + timedelta(days=1)):
			progress.observe(make_card(due=new), state, None, NOW)
		self.assertEqual((state.original_due, state.due_moves), (due, 1))

	def test_first_sight_without_activity_starts_the_idle_clock(self):
		state = make_state()
		progress.observe(make_card(), state, None, NOW)
		self.assertEqual(state.last_progress_at, NOW)
		progress.observe(make_card(), state, None, NOW + timedelta(days=1))
		self.assertEqual(state.last_progress_at, NOW)

	def test_progress_only_moves_forward(self):
		state = make_state()
		old = NOW - timedelta(days=30)
		progress.observe(make_card(), state, {"m9": old, "m1": old - timedelta(days=1)}, NOW)
		self.assertEqual(state.last_progress_at, old)
		progress.observe(make_card(), state, {"m9": NOW}, NOW)
		progress.observe(make_card(), state, {"m9": old, "m1": old - timedelta(days=1)}, NOW)
		self.assertEqual(state.last_progress_at, NOW)

	def test_blocked_reason_means_blocked(self):
		state = make_state(blocked_reason="waiting for the syllabus")
		self.assertEqual(self.reasons(make_card(), state), ["blocked"])

	def blocked(self, card=None):
		state = make_state()
		progress.block(card or make_card(), state, "waiting", NOW)
		return state

	def test_a_block_ends_when_the_assignees_change(self):
		state = self.blocked()
		progress.observe(make_card(), state, None, NOW)
		self.assertEqual(state.blocked_reason, "waiting")
		progress.observe(make_card(member_ids=("m2",)), state, None, NOW)
		self.assertIsNone(state.blocked_reason)
		self.assertIsNone(state.blocked_at)
		# The order Trello gives them in is not a change.
		state = self.blocked(make_card(member_ids=("m1", "m2")))
		progress.observe(make_card(member_ids=("m2", "m1")), state, None, NOW)
		self.assertEqual(state.blocked_reason, "waiting")

	def test_a_block_ends_when_an_assignee_acts_after_it(self):
		later, before = NOW + timedelta(hours=1), NOW - timedelta(hours=1)
		for activity, still_blocked in (
			({"m1": later}, False),
			({"m1": NOW}, True),
			({"m1": before}, True),
			({"m2": later}, True),
			({"m1": before, "m2": later}, True),
			(None, True),
		):
			with self.subTest(activity=activity):
				state = self.blocked()
				progress.observe(make_card(), state, activity, NOW + timedelta(days=1))
				self.assertEqual(bool(state.blocked_reason), still_blocked)

	def test_backlog_cards_need_no_person_date_or_progress(self):
		quiet = NOW - timedelta(days=30)
		card = make_card(due=None, member_ids=(), backlog=True)
		self.assertEqual(self.reasons(card, make_state(last_progress_at=quiet)), [])
		card = make_card(due=NOW - timedelta(days=1), backlog=True)
		state = make_state(last_progress_at=quiet, blocked_reason="x", due_moves=2)
		self.assertEqual(self.reasons(card, state), ["overdue", "blocked", "moved_twice"])

	def test_order_is_overdue_then_by_date_then_undated_then_done(self):
		day = timedelta(days=1)
		cards = [
			make_card(due=NOW - 9 * day, done=True),
			make_card(due=None),
			make_card(due=NOW + 2 * day),
			make_card(due=NOW + day),
			make_card(due=NOW - day),
			make_card(due=NOW - 2 * day),
		]
		found = sorted(cards, key=lambda c: progress.order(c, NOW))
		self.assertEqual(found, [cards[i] for i in (5, 4, 3, 2, 1, 0)])

	def test_no_assignee_and_no_due(self):
		card = make_card(due=None, member_ids=())
		self.assertEqual(self.reasons(card, make_state()), ["no_assignee", "no_due"])

	def test_done_card_has_no_reasons(self):
		state = make_state(
			original_due=NOW - timedelta(days=30),
			last_progress_at=NOW - timedelta(days=30),
			blocked_reason="x",
			due_moves=3,
		)
		card = make_card(due=None, member_ids=(), done=True)
		self.assertEqual(self.reasons(card, state), [])

	def reported(self, reasons, days_ago):
		return make_state(
			reported_signature=progress.signature(reasons),
			reported_at=NOW - timedelta(days=days_ago),
		)

	def test_report_when_reasons_change(self):
		self.assertTrue(progress.should_report(["idle"], make_state(), NOW))
		state = self.reported(["idle"], 1)
		self.assertTrue(progress.should_report(["idle", "overdue"], state, NOW))

	def test_no_repeat_within_3_days(self):
		state = self.reported(["overdue", "idle"], 2)
		self.assertFalse(progress.should_report(["idle", "overdue"], state, NOW))

	def test_repeat_at_3_days(self):
		state = self.reported(["idle"], 3)
		self.assertTrue(progress.should_report(["idle"], state, NOW))

	def test_a_daily_run_starting_seconds_early_still_repeats_on_day_3(self):
		state = self.reported(["idle"], 3)
		state.reported_at += timedelta(seconds=5)
		self.assertTrue(progress.should_report(["idle"], state, NOW))

	def test_nothing_to_report_without_reasons(self):
		self.assertFalse(progress.should_report([], self.reported(["idle"], 9), NOW))

	def test_state_survives_the_database(self):
		due = NOW + timedelta(days=5, microseconds=123000)
		state = frappe.new_doc("Gradex Card State")
		state.card_id = "testprogresscard"
		progress.observe(make_card(due=due), state, None, NOW)
		state.insert(ignore_permissions=True)
		state = frappe.get_doc("Gradex Card State", "testprogresscard")
		progress.observe(make_card(due=due), state, None, NOW)
		self.assertEqual(state.due_moves, 0)
		progress.observe(make_card(due=due + timedelta(days=1)), state, None, NOW)
		state.reported_signature = progress.signature(["idle"])
		state.reported_at = NOW
		state.save(ignore_permissions=True)
		state = frappe.get_doc("Gradex Card State", "testprogresscard")
		self.assertEqual((state.due_moves, state.original_due), (1, due))
		self.assertFalse(progress.should_report(["idle"], state, NOW))
