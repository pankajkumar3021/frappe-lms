import re
from datetime import datetime, timedelta
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from gradex_agent import cards
from gradex_agent.tests.utils import make_user, setup_settings
from gradex_agent.trello import Card, TrelloError

OWNER = "gradex-owner@example.com"
ASHA = "gradex-asha@example.com"
RAVI = "gradex-ravi@example.com"
OUTSIDER = "gradex-outsider@example.com"
NAMES = {OWNER: "Priya Owner", ASHA: "Asha Rao", RAVI: "Ravi Iyer", OUTSIDER: "Omar Out"}
NOW = datetime(2030, 1, 15, 9, 0)
DUE = datetime(2030, 1, 20, 17, 0)
LATER = datetime(2030, 1, 27, 17, 0)


class TestCards(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for email in NAMES:
			make_user(email)

	def setUp(self):
		frappe.db.savepoint("cards_test")
		self.addCleanup(frappe.db.rollback, save_point="cards_test")
		for email, name in NAMES.items():
			frappe.db.set_value("User", email, "full_name", name)
		setup_settings(OWNER, [ASHA, RAVI])
		settings = frappe.get_single("Gradex Settings")
		settings.team[0].trello_member_id = "masha"
		settings.team[1].trello_member_id = "mravi"
		settings.disha_member_id = "mdisha"
		settings.save(ignore_permissions=True)

		self.cards = [
			Card("c1", "Notes", "https://trello.com/c/c1", "Doing", ["masha"], DUE, False),
			Card("c2", "Quiz", "https://trello.com/c/c2", "Doing", ["mravi"], None, False),
		]
		self.items = [{"id": "i1", "name": "Draft", "state": "incomplete"}]
		# Nothing may reach Trello or commit test data.
		self.mock("gradex_agent.trello._request", side_effect=AssertionError("real Trello call"))
		self.commit = self.mock("frappe.db.commit")
		self.log_error = self.mock("frappe.log_error")
		self.mock("gradex_agent.cards.now_datetime", return_value=NOW)
		self.mock("gradex_agent.trello.open_cards", side_effect=lambda: self.cards)
		self.mock("gradex_agent.trello.list_names", return_value={"l1": "Doing", "l2": "Done"})
		self.mock("gradex_agent.trello.checklists", side_effect=lambda _: [self.checklist()])
		self.mock("gradex_agent.trello.board_checklists", side_effect=lambda: {"c1": [self.checklist()]})
		self.activity = self.mock("gradex_agent.trello.human_activity", return_value={})
		self.create_card = self.mock("gradex_agent.trello.create_card", return_value="c3")
		self.update_card = self.mock("gradex_agent.trello.update_card")
		self.comment = self.mock("gradex_agent.trello.comment")
		self.tick = self.mock("gradex_agent.trello.tick")

	def mock(self, target, **kwargs):
		patcher = patch(target, **kwargs)
		self.addCleanup(patcher.stop)
		return patcher.start()

	def checklist(self):
		return {"id": "k1", "name": "Steps", "checkItems": self.items}

	def state(self, card_id="c1"):
		return frappe.get_doc("Gradex Card State", card_id)

	def make_state(self, card_id="c1", **values):
		frappe.get_doc({"doctype": "Gradex Card State", "card_id": card_id, **values}).insert(
			ignore_permissions=True
		)

	def note(self) -> str:
		self.comment.assert_called_once()
		return self.comment.call_args.args[1]

	def assert_nothing_written(self):
		for write in (self.create_card, self.update_card, self.comment, self.tick):
			write.assert_not_called()

	def test_due_change_is_audited(self):
		cards.update("c1", ASHA, "exam moved", due=LATER)
		self.update_card.assert_called_once_with("c1", due=LATER)
		note = self.note()
		for part in ("20 Jan 2030 17:00", "27 Jan 2030 17:00", "Asha Rao", "exam moved"):
			self.assertIn(part, note)
		self.assertNotIn("@", note)
		self.commit.assert_called()

	def test_due_change_is_recorded_as_a_move(self):
		cards.update("c1", OWNER, "exam moved", due="2030-01-27 17:00:00")
		state = self.state()
		self.assertEqual(state.original_due, DUE)
		self.assertEqual(state.last_due, LATER)
		self.assertEqual(state.due_moves, 1)

	def test_second_move_keeps_the_first_date(self):
		self.make_state(original_due=DUE - timedelta(days=7), last_due=DUE, due_moves=1)
		cards.update("c1", OWNER, "again", due=LATER)
		self.assertEqual(self.state().original_due, DUE - timedelta(days=7))
		self.assertEqual(self.state().due_moves, 2)

	def test_due_change_on_an_unseen_card_does_not_restart_the_idle_clock(self):
		self.activity.return_value = {"masha": NOW - timedelta(days=30)}
		cards.update("c1", OWNER, "exam moved", due=LATER)
		self.assertEqual(self.state().last_progress_at, NOW - timedelta(days=30))

	def test_aware_due_is_read_in_site_time(self):
		cards.update("c1", OWNER, "why", due="2030-01-27T11:30:00Z")
		self.update_card.assert_called_once_with("c1", due=LATER)

	def test_vague_due_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			cards.update("c1", OWNER, "why", due="next Friday")
		self.assert_nothing_written()

	def test_reassigning_names_old_and_new_and_keeps_disha(self):
		self.cards[0].member_ids = ["masha", "mdisha"]
		cards.update("c1", OWNER, "handover", assignee_users=[RAVI])
		self.update_card.assert_called_once_with("c1", member_ids=["mdisha", "mravi"])
		self.assertIn("assignees: Asha Rao -> Ravi Iyer", self.note())

	def test_moving_a_card_uses_the_board_list_name(self):
		cards.update("c1", OWNER, "finished", list_name=" done ")
		self.update_card.assert_called_once_with("c1", list_name="Done")
		self.assertIn("list: Doing -> Done", self.note())

	def test_no_change_writes_nothing(self):
		cards.update("c1", OWNER, "why", due=DUE, assignee_users=[ASHA], list_name="doing")
		cards.update("c1", OWNER, "why", due="")
		self.assert_nothing_written()

	def test_assigning_outside_the_team_changes_nothing(self):
		for call in (
			lambda: cards.update("c1", OWNER, "why", due=LATER, assignee_users=[RAVI, OUTSIDER]),
			lambda: cards.create("New", "Doing", [OUTSIDER], None, OWNER, "why"),
		):
			with self.assertRaises(frappe.ValidationError) as caught:
				call()
			self.assertNotIn("@", str(caught.exception))
		self.assert_nothing_written()

	def test_unknown_card_or_list_is_refused(self):
		for call in (
			lambda: cards.add_comment("zz", "hi", OWNER),
			lambda: cards.update("c1", OWNER, "why", list_name="Nowhere"),
			lambda: cards.create("New", "Nowhere", [], None, OWNER, "why"),
		):
			with self.assertRaises(frappe.ValidationError):
				call()
		self.assert_nothing_written()

	def test_a_reason_is_required(self):
		with self.assertRaises(frappe.ValidationError):
			cards.update("c1", OWNER, "  ", due=LATER)
		self.assert_nothing_written()

	def test_no_comment_when_the_update_fails(self):
		self.update_card.side_effect = TrelloError("down")
		with self.assertRaises(TrelloError):
			cards.update("c1", OWNER, "why", due=LATER)
		self.comment.assert_not_called()
		self.assertFalse(frappe.db.exists("Gradex Card State", "c1"))

	def test_a_failed_audit_comment_says_the_change_was_made(self):
		self.comment.side_effect = TrelloError("down")
		with self.assertRaises(cards.AuditError) as caught:
			cards.create("New", "Doing", [ASHA], DUE, OWNER, "why")
		self.assertEqual(caught.exception.card_id, "c3")
		self.assertIn("Reason: why", self.log_error.call_args.args[1])
		self.assertEqual(self.state("c3").original_due, DUE)

	def test_create(self):
		card_id = cards.create("Ask asha, " + ASHA, "doing", [ASHA, ASHA], DUE, OWNER, "new term")
		self.assertEqual(card_id, "c3")
		self.create_card.assert_called_once_with("Ask asha, Asha Rao", "Doing", ["masha"], DUE)
		self.assertEqual(self.state("c3").original_due, DUE)
		note = self.note()
		for part in ("Asha Rao", "Priya Owner", "new term", "20 Jan 2030 17:00"):
			self.assertIn(part, note)
		self.assertNotIn("@", note)

	def test_assignee_comment_is_progress(self):
		self.make_state(blocked_reason="waiting", last_progress_at=NOW - timedelta(days=9))
		cards.add_comment("c1", "done half", ASHA)
		self.assertEqual(self.note(), "Asha Rao (via Disha): done half")
		self.assertEqual(self.state().last_progress_at, NOW)
		self.assertFalse(self.state().blocked_reason)

	def test_another_persons_comment_is_not_progress(self):
		self.make_state(blocked_reason="waiting", last_progress_at=NOW - timedelta(days=9))
		cards.add_comment("c1", "any news?", OWNER)
		self.assertEqual(self.state().blocked_reason, "waiting")
		self.assertEqual(self.state().last_progress_at, NOW - timedelta(days=9))

	def test_no_progress_when_the_comment_fails(self):
		self.comment.side_effect = TrelloError("down")
		with self.assertRaises(TrelloError):
			cards.add_comment("c1", "hi", ASHA)
		self.assertFalse(frappe.db.exists("Gradex Card State", "c1"))

	def test_assignee_tick_is_progress_and_audited(self):
		self.make_state(blocked_reason="waiting")
		cards.tick_item("c1", "i1", ASHA, "finished draft")
		self.tick.assert_called_once_with("c1", "i1")
		self.assertIn("Draft", self.note())
		self.assertIn("not done -> done", self.note())
		self.assertFalse(self.state().blocked_reason)
		self.assertEqual(self.state().last_progress_at, NOW)

	def test_tick_of_a_done_or_foreign_item(self):
		self.items[0]["state"] = "complete"
		cards.tick_item("c1", "i1", ASHA, "why")
		with self.assertRaises(frappe.ValidationError):
			cards.tick_item("c1", "other", ASHA, "why")
		self.assert_nothing_written()

	def test_mark_blocked(self):
		cards.mark_blocked("c1", "no answer key\nfrom " + RAVI, ASHA)
		self.assertEqual(self.state().blocked_reason, "no answer key from Ravi Iyer")
		self.assertIn("blocked: none -> no answer key from Ravi Iyer", self.note())
		self.assertIn("Asha Rao", self.note())

	def block(self):
		cards.mark_blocked("c1", "no answer key", ASHA)
		self.comment.reset_mock()
		self.assertEqual(self.state().blocked_at, NOW)

	def test_reassigning_ends_the_block(self):
		self.cards[0].member_ids = ["masha", "mdisha"]
		self.block()
		cards.update("c1", OWNER, "exam moved", due=LATER)
		self.assertEqual(self.state().blocked_reason, "no answer key")
		cards.update("c1", OWNER, "handover", assignee_users=[RAVI])
		self.assertFalse(self.state().blocked_reason)
		self.assertIsNone(self.state().blocked_at)

	def test_reassigning_on_trello_ends_the_block(self):
		self.block()
		self.cards[0].member_ids = ["mravi"]
		cards.update("c1", OWNER, "exam moved", due=LATER)
		self.assertFalse(self.state().blocked_reason)

	def test_blocking_again_for_the_same_reason_counts_from_now(self):
		self.block()
		later = NOW + timedelta(hours=2)
		with patch("gradex_agent.cards.now_datetime", return_value=later):
			cards.mark_blocked("c1", "no answer key", ASHA)
		self.assertEqual(self.state().blocked_at, later)
		self.comment.assert_not_called()

	def test_clear_blocked(self):
		self.block()
		cards.clear_blocked("c1", "key sent", OWNER)
		self.assertFalse(self.state().blocked_reason)
		note = self.note()
		for part in ("blocked: no answer key -> none", "Priya Owner", "Reason: key sent"):
			self.assertIn(part, note)
		self.comment.reset_mock()
		with self.assertRaisesRegex(frappe.ValidationError, "not marked blocked"):
			cards.clear_blocked("c1", "again", OWNER)
		self.comment.assert_not_called()

	def test_a_block_stays_if_the_note_about_clearing_it_fails(self):
		self.block()
		self.comment.side_effect = TrelloError("down")
		with self.assertRaises(TrelloError):
			cards.clear_blocked("c1", "key sent", OWNER)
		self.assertEqual(self.state().blocked_reason, "no answer key")

	def test_an_assignees_date_or_list_change_is_progress(self):
		for change in ({"due": LATER}, {"list_name": "Done"}):
			with self.subTest(change=change):
				frappe.db.delete("Gradex Card State")
				self.make_state(blocked_reason="waiting", last_progress_at=NOW - timedelta(days=9))
				cards.update("c1", ASHA, "why", **change)
				self.assertEqual(self.state().last_progress_at, NOW)
				self.assertFalse(self.state().blocked_reason)

	def test_other_changes_are_not_progress(self):
		for actor, change in (
			(OWNER, {"due": LATER}),
			(OWNER, {"list_name": "Done"}),
			(RAVI, {"list_name": "Done"}),
			(ASHA, {"assignee_users": [RAVI]}),
		):
			with self.subTest(actor=actor, change=change):
				frappe.db.delete("Gradex Card State")
				self.make_state(last_progress_at=NOW - timedelta(days=9))
				cards.update("c1", actor, "why", **change)
				self.assertEqual(self.state().last_progress_at, NOW - timedelta(days=9))

	def test_the_idle_clock_starts_when_a_card_leaves_the_backlog(self):
		self.cards[0].backlog = True
		self.make_state(last_progress_at=NOW - timedelta(days=30))
		cards.update("c1", OWNER, "start", list_name="Done")
		self.assertEqual(self.state().last_progress_at, NOW)

	def test_my_cards_and_board_are_in_reminder_order(self):
		self.cards = [
			Card("done", "x", "u", "Done", ["masha"], NOW - timedelta(days=9), True),
			Card("undated", "x", "u", "Doing", ["masha"], None, False),
			Card("soon", "x", "u", "Doing", ["masha"], NOW + timedelta(days=1), False),
			Card("late", "x", "u", "Doing", ["masha"], NOW - timedelta(days=1), False),
		]
		self.assertEqual([c["id"] for c in cards.my_cards(ASHA)], ["late", "soon", "undated"])
		self.assertEqual([c["id"] for c in cards.board()], ["late", "soon", "undated", "done"])

	def test_assert_owns(self):
		cards.assert_owns(ASHA, "c1")
		for user, card_id in ((ASHA, "c2"), (ASHA, "zz"), (OUTSIDER, "c1"), (None, "c1")):
			with self.assertRaises(frappe.PermissionError):
				cards.assert_owns(user, card_id)

	def test_my_cards_are_only_open_own_cards(self):
		self.cards.append(Card("c4", "Old", "u", "Done", ["masha"], None, True))
		self.assertEqual([c["id"] for c in cards.my_cards(ASHA)], ["c1"])
		self.assertEqual(cards.my_cards(OUTSIDER), [])

	def test_board_has_names_not_emails_or_user_ids(self):
		self.cards[0].name = f"Call {OUTSIDER} and x.y@school.in"
		self.cards[0].member_ids = ["masha", "mdisha", "mstranger"]
		self.items[0]["name"] = f"Mail {ASHA}"
		self.make_state(original_due=DUE, due_moves=1, blocked_reason=f"ask {RAVI}", last_progress_at=NOW)
		board = cards.board()
		self.assertEqual(
			board[0],
			{
				"id": "c1",
				"name": "Call Omar Out and [email]",
				"url": "https://trello.com/c/c1",
				"list": "Doing",
				"assignees": ["Asha Rao", "someone not on the team list"],
				"due": "2030-01-20 17:00",
				"done": False,
				"original_due": "2030-01-20 17:00",
				"due_moves": 1,
				"last_progress_at": "2030-01-15 09:00",
				"blocked_reason": "ask Ravi Iyer",
				"checklists": [{"name": "Steps", "items": [{"id": "i1", "name": "Mail Asha Rao", "done": False}]}],
			},
		)
		self.assertIsNone(board[1]["due"])
		self.assertIsNone(board[1]["original_due"])
		self.assertIsNone(re.search("@", frappe.as_json(board)))

	def test_a_name_that_is_an_email_is_not_shown(self):
		frappe.db.set_value("User", ASHA, "full_name", ASHA)
		self.assertEqual(cards.board()[0]["assignees"], ["a team member"])

	def test_a_failed_state_save_does_not_hide_the_change(self):
		self.mock("frappe.model.document.Document.save", side_effect=frappe.TimestampMismatchError)
		for call, comments in (
			(lambda: cards.create("New", "Doing", [ASHA], DUE, OWNER, "why"), 1),
			(lambda: cards.update("c1", OWNER, "why", due=LATER), 1),
			(lambda: cards.add_comment("c1", "half done", ASHA), 1),
			(lambda: cards.tick_item("c1", "i1", ASHA, "why"), 1),
			(lambda: cards.mark_blocked("c1", "stuck", ASHA), 1),
		):
			self.comment.reset_mock()
			self.log_error.reset_mock()
			self.commit.reset_mock()
			call()
			self.assertEqual(self.comment.call_count, comments)
			self.log_error.assert_called_once()
			self.commit.assert_called_once()

	def test_the_note_is_posted_before_the_state_is_saved(self):
		self.comment.side_effect = lambda *_: self.assertFalse(
			frappe.db.exists("Gradex Card State", "c1")
		)
		cards.update("c1", OWNER, "why", due=LATER)
		self.comment.assert_called_once()
		self.assertEqual(self.state().due_moves, 1)

	def test_a_failed_note_still_records_the_due_move(self):
		self.comment.side_effect = TrelloError("down")
		with self.assertRaises(cards.AuditError):
			cards.update("c1", OWNER, "why", due=LATER)
		self.assertEqual(self.state().due_moves, 1)

	def test_over_long_input_is_refused_before_any_write(self):
		for call in (
			lambda: cards.update("c1", OWNER, "r" * 1001, due=LATER),
			lambda: cards.tick_item("c1", "i1", ASHA, "r" * 1001),
			lambda: cards.mark_blocked("c1", "r" * 1001, ASHA),
			lambda: cards.add_comment("c1", "t" * 15001, ASHA),
			lambda: cards.create("n" * 501, "Doing", [], None, OWNER, "why"),
			lambda: cards.create("New", "Doing", [], None, OWNER, "r" * 1001),
		):
			with self.assertRaises(frappe.ValidationError):
				call()
		self.assert_nothing_written()

	def test_the_longest_input_fits_in_a_trello_comment(self):
		self.items[0]["name"] = "i" * 16384
		self.make_state(blocked_reason="o" * 1000)
		cards.mark_blocked("c1", "r" * 1000, ASHA)
		cards.tick_item("c1", "i1", ASHA, "r" * 1000)
		cards.create("n" * 500, "Doing", [ASHA, RAVI], DUE, OWNER, "r" * 1000)
		cards.add_comment("c1", "t" * 15000, ASHA)
		self.assertEqual(self.comment.call_count, 4)
		for posted in self.comment.call_args_list:
			self.assertLessEqual(len(posted.args[1]), 16384)

	def test_due_has_no_microseconds(self):
		cards.update("c1", OWNER, "why", due=DUE.replace(microsecond=5))
		self.assert_nothing_written()
		cards.update("c1", OWNER, "why", due=LATER.replace(microsecond=123456))
		self.update_card.assert_called_once_with("c1", due=LATER)
