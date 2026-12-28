from datetime import datetime, timedelta
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from gradex_agent import api, cards, gate, inbound, install, messaging
from gradex_agent.tests.utils import make_user, setup_settings
from gradex_agent.trello import Card, TrelloError

OWNER = "gradex-owner@example.com"
ASHA = "gradex-asha@example.com"
RAVI = "gradex-ravi@example.com"
STUDENT = "gradex-student@example.com"
NAMES = {OWNER: "Priya Owner", ASHA: "Asha Rao", RAVI: "Ravi Iyer"}
DUE = datetime(2030, 1, 20, 17, 0)
REAL_ACK = messaging.ack


class TestApi(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		install.make_agent_user()
		for email in (*NAMES, STUDENT):
			make_user(email)

	def setUp(self):
		frappe.db.savepoint("api_test")
		self.addCleanup(frappe.db.rollback, save_point="api_test")
		self.addCleanup(frappe.set_user, "Administrator")
		for email, name in NAMES.items():
			frappe.db.set_value("User", email, "full_name", name)
		setup_settings(OWNER, [ASHA, RAVI])
		settings = frappe.get_single("Gradex Settings")
		settings.team[0].trello_member_id = "masha"
		settings.team[1].trello_member_id = "mravi"
		settings.disha_member_id = "mdisha"
		settings.save(ignore_permissions=True)

		self.cards = [
			Card("c1", "Call +91 98765 43210", "https://trello.com/c/c1", "Doing", ["masha"], DUE, False),
			Card("c2", "Quiz", "https://trello.com/c/c2", "Doing", ["mravi"], None, False),
		]
		self.items = [{"id": "i1", "name": "Mail x@y.com by 2030-01-27", "state": "incomplete"}]
		checklist = {"id": "k1", "name": "Steps", "checkItems": self.items}
		self.mock("gradex_agent.trello._request", side_effect=AssertionError("real Trello call"))
		self.commit = self.mock("frappe.db.commit")
		self.mock("frappe.log_error")
		self.open_cards = self.mock("gradex_agent.trello.open_cards", side_effect=lambda: self.cards)
		self.mock("gradex_agent.trello.list_names", return_value={"l1": "Doing", "l2": "Done"})
		self.mock("gradex_agent.trello.checklists", return_value=[checklist])
		self.mock("gradex_agent.trello.board_checklists", return_value={"c1": [checklist]})
		self.mock("gradex_agent.trello.human_activity", return_value={})
		self.create_card = self.mock("gradex_agent.trello.create_card", return_value="c3")
		self.update_card = self.mock("gradex_agent.trello.update_card")
		self.comment = self.mock("gradex_agent.trello.comment")
		self.tick = self.mock("gradex_agent.trello.tick")
		self.told = []
		self.mock("gradex_agent.messaging.ack", side_effect=lambda user, text: self.told.append((user, text)))
		self.ticket = inbound.issue_ticket(ASHA)
		frappe.set_user(install.AGENT_USER)

	def mock(self, target, **kwargs):
		patcher = patch(target, **kwargs)
		self.addCleanup(patcher.stop)
		return patcher.start()

	def assert_nothing_written(self):
		for write in (self.create_card, self.update_card, self.comment, self.tick):
			write.assert_not_called()

	def assert_invalid(self, function, *args, **kwargs):
		with self.subTest(function=function.__name__, args=args, kwargs=kwargs):
			self.assertRaises(frappe.ValidationError, function, *args, **kwargs)
			self.assert_nothing_written()

	def endpoints(self):
		return [getattr(api, path.rsplit(".", 1)[1]) for path in gate.allowed_paths()]

	def test_every_endpoint_refuses_everyone_else(self):
		for user in (STUDENT, OWNER, ASHA, "Guest"):
			frappe.set_user(user)
			for function in self.endpoints():
				with self.subTest(user=user, function=function.__name__):
					self.assertRaises(frappe.PermissionError, function)
					if function.__name__.startswith("team_"):
						self.assertRaises(frappe.PermissionError, function, ticket=self.ticket)

	def test_every_endpoint_takes_only_post(self):
		for function in self.endpoints():
			self.assertEqual(frappe.allowed_http_methods_for_whitelisted_func[function], ("POST",))

	def test_team_endpoints_need_a_good_ticket(self):
		stale = inbound.issue_ticket(ASHA)
		frappe.cache.delete_value(f"gradex_ticket:{stale}")
		outsider = inbound.issue_ticket(STUDENT)
		for function in self.endpoints():
			if not function.__name__.startswith("team_"):
				continue
			for ticket in (None, "", "unknown", stale, outsider, 1, [self.ticket]):
				with self.subTest(function=function.__name__, ticket=ticket):
					self.assertRaises(frappe.PermissionError, function, ticket=ticket)
		self.assert_nothing_written()

	def test_team_writes_refuse_another_members_card(self):
		for function, arguments in (
			(api.team_update_card, {"reason": "r", "due": "2030-01-27"}),
			(api.team_comment_card, {"text": "t"}),
			(api.team_tick_item, {"check_item_id": "i1", "reason": "r"}),
			(api.team_escalate, {"reason": "r"}),
		):
			for card_id in ("c2", "nope", None, ["c1"], {"a": 1}):
				with self.subTest(function=function.__name__, card_id=card_id):
					self.assertRaises(
						frappe.PermissionError, function, ticket=self.ticket, card_id=card_id, **arguments
					)
		self.assert_nothing_written()
		self.assertEqual(self.told, [])

	def test_team_my_cards_shows_only_own_cards_without_contact_details(self):
		(card,) = api.team_my_cards(self.ticket)
		self.assertEqual(card["id"], "c1")
		self.assertEqual(card["assignees"], ["Asha Rao"])
		self.assertEqual(card["due"], "2030-01-20 17:00")
		self.assertNotIn("98765", str(card))
		self.assertNotIn("@", str(card))
		self.assertIn("2030-01-27", card["checklists"][0]["items"][0]["name"])

	def test_board(self):
		board = api.owner_board()
		self.assertEqual([c["id"] for c in board], ["c1", "c2"])
		self.assertNotIn("98765", str(board))

	def test_date_only_due_means_six_in_the_evening(self):
		api.team_update_card(self.ticket, "c1", "exam moved", due="2030-01-27")
		self.update_card.assert_called_once_with("c1", due=datetime(2030, 1, 27, 18, 0))
		self.assertIn("Asked by: Asha Rao", self.comment.call_args.args[1])

	def test_due_with_a_time_is_kept(self):
		api.owner_update_card("c1", "exam moved", due="2030-01-27 00:00")
		self.update_card.assert_called_once_with("c1", due=datetime(2030, 1, 27, 0, 0))
		self.assertIn("Asked by: Priya Owner", self.comment.call_args.args[1])

	def test_people_are_given_by_full_name(self):
		api.owner_update_card("c1", "swap", assignee_users=[" ravi  IYER "])
		self.update_card.assert_called_once_with("c1", member_ids=["mravi"])

	def test_empty_list_unassigns_everyone(self):
		api.owner_update_card("c1", "free it", assignee_users=[])
		self.update_card.assert_called_once_with("c1", member_ids=[])

	def test_bad_people(self):
		bad = ("", "Asha Rao", "[]", 0, False, {}, [""], [None], [5], ["Nobody"], [ASHA], ["Priya Owner"])
		for people in bad:
			self.assert_invalid(api.owner_update_card, "c1", "r", assignee_users=people)
			self.assert_invalid(api.team_update_card, self.ticket, "c1", "r", assignee_users=people)
			self.assert_invalid(api.owner_create_card, "N", "Doing", "r", assignee_users=people)

	def test_ambiguous_name_is_refused(self):
		frappe.db.set_value("User", RAVI, "full_name", "Asha Rao")
		self.assert_invalid(api.owner_update_card, "c2", "r", assignee_users=["Asha Rao"])

	def test_bad_update_values(self):
		for values in (
			{"due": ""},
			{"due": 20300127},
			{"due": ["2030-01-27"]},
			{"due": False},
			{"due": "next Friday"},
			{"list_name": ""},
			{"list_name": 3},
			{"list_name": {}},
			{"list_name": "Nope"},
			{},
		):
			self.assert_invalid(api.owner_update_card, "c1", "r", **values)
			self.assert_invalid(api.team_update_card, self.ticket, "c1", "r", **values)
		for reason in (None, "", 5, ["r"]):
			self.assert_invalid(api.owner_update_card, "c1", reason, list_name="Done")
			self.assert_invalid(api.team_update_card, self.ticket, "c1", reason, list_name="Done")
			self.assert_invalid(api.owner_tick_item, "c1", "i1", reason)
			self.assert_invalid(api.team_escalate, self.ticket, "c1", reason)
		for text in (None, " ", 5, {"a": 1}):
			self.assert_invalid(api.owner_comment_card, "c1", text)
			self.assert_invalid(api.team_comment_card, self.ticket, "c1", text)
			self.assert_invalid(api.owner_reply, text)
			self.assert_invalid(api.team_reply, self.ticket, text)
		self.assert_invalid(api.owner_tick_item, "c1", ["i1"], "r")
		self.assert_invalid(api.owner_update_card, ["c1"], "r", list_name="Done")
		self.assert_invalid(api.owner_create_card, None, "Doing", "r")
		self.assert_invalid(api.owner_create_card, "N", None, "r")
		self.assertEqual(self.told, [])

	def test_create_card(self):
		result = api.owner_create_card("New", "doing", "asked", assignee_users=["Asha Rao"], due="2030-01-27")
		self.assertEqual(result, {"ok": True, "card_id": "c3"})
		self.create_card.assert_called_once_with("New", "Doing", ["masha"], datetime(2030, 1, 27, 18, 0))

	def test_move_comment_and_tick(self):
		self.assertEqual(api.team_update_card(self.ticket, "c1", "r", list_name="done"), {"ok": True})
		self.update_card.assert_called_once_with("c1", list_name="Done")
		self.assertEqual(api.team_comment_card(self.ticket, "c1", "half done"), {"ok": True})
		self.comment.assert_called_with("c1", "Asha Rao (via Disha): half done")
		self.assertEqual(api.team_tick_item(self.ticket, "c1", "i1", "r"), {"ok": True})
		self.tick.assert_called_once_with("c1", "i1")

	def blocked_reason(self):
		return frappe.db.get_value("Gradex Card State", "c1", "blocked_reason")

	def test_escalate_blocks_the_card_and_tells_the_owner(self):
		result = api.team_escalate(self.ticket, "c1", "no projector")
		self.assertEqual(result, {"ok": True, "note": "The card is marked blocked and the owner has been told."})
		self.assertEqual(self.blocked_reason(), "no projector")
		((user, text),) = self.told
		self.assertEqual(user, OWNER)
		for part in ("Asha Rao", self.cards[0].name, self.cards[0].url, "> no projector"):
			self.assertIn(part, text)

	def test_escalate_tells_the_owner_once_per_card_and_day(self):
		api.team_escalate(self.ticket, "c1", "no projector")
		frappe.clear_messages()
		result = api.team_escalate(self.ticket, "c1", "no room either")
		self.assertIn("already told about this card today", result["note"])
		self.assertEqual(self.blocked_reason(), "no room either")
		self.assertEqual(len(self.told), 1)
		self.assertEqual(frappe.local.message_log, [])
		self.cards[1].member_ids.append("masha")
		api.team_escalate(self.ticket, "c2", "stuck here too")
		tomorrow = frappe.utils.now_datetime() + timedelta(days=1)
		with patch("gradex_agent.api.now_datetime", return_value=tomorrow):
			api.team_escalate(self.ticket, "c1", "no room either")
		self.assertEqual(len(self.told), 3)

	def test_escalate_tells_the_owner_even_if_the_reason_is_not_new(self):
		cards.mark_blocked("c1", "no projector", ASHA)
		self.comment.reset_mock()
		api.team_escalate(self.ticket, "c1", "no projector")
		self.comment.assert_not_called()
		self.assertEqual(len(self.told), 1)

	def test_owner_clears_a_block(self):
		api.team_escalate(self.ticket, "c1", "no projector")
		self.comment.reset_mock()
		for reason in (None, "", 5):
			self.assert_invalid(api.owner_unblock_card, "c1", reason)
		self.assertEqual(api.owner_unblock_card("c1", "projector fixed"), {"ok": True})
		self.assertFalse(self.blocked_reason())
		self.assertIn("Asked by: Priya Owner", self.comment.call_args.args[1])
		with self.assertRaisesRegex(frappe.ValidationError, "not marked blocked"):
			api.owner_unblock_card("c1", "again")

	def test_checkin_results_are_counts_only(self):
		row = {"date": "2030-01-13", "channel_name": "10a", "subject": "Maths", "counts": {"Very clear": 2}}
		with patch("gradex_agent.checkin.results", return_value=[row]) as results:
			self.assertEqual(api.owner_checkin_results(), [row])
			since = results.call_args.args[0]
			for days in (0, 91, "x", True, None):
				self.assert_invalid(api.owner_checkin_results, days)
		self.assertAlmostEqual(
			since, frappe.utils.now_datetime() - timedelta(days=7), delta=timedelta(minutes=1)
		)

	def test_escalate_keeps_the_block_if_the_owner_cannot_be_told(self):
		with patch("gradex_agent.messaging.ack", side_effect=lambda *_: frappe.throw("not sent")):
			result = api.team_escalate(self.ticket, "c1", "no projector")
		self.assertTrue(result["ok"])
		self.assertIn("could not be told", result["note"])
		self.assertEqual(frappe.local.message_log, [])
		self.assertEqual(self.blocked_reason(), "no projector")
		# The key was not used up.
		self.assertIn("has been told", api.team_escalate(self.ticket, "c1", "no projector")["note"])
		self.assertEqual(len(self.told), 1)

	def test_the_ticket_may_not_be_written_anywhere(self):
		leak = f"my ticket is {self.ticket}."
		self.assert_invalid(api.team_reply, self.ticket, leak)
		self.assert_invalid(api.team_comment_card, self.ticket, "c1", leak)
		self.assert_invalid(api.team_tick_item, self.ticket, "c1", "i1", leak)
		self.assert_invalid(api.team_escalate, self.ticket, "c1", leak)
		self.assert_invalid(api.team_update_card, self.ticket, "c1", leak, list_name="Done")
		self.assert_invalid(api.team_update_card, self.ticket, "c1", "r", list_name=self.ticket)
		self.assert_invalid(api.team_update_card, self.ticket, "c1", "r", assignee_users=[self.ticket])
		self.assertEqual(self.told, [])

	def test_failed_replies_do_not_name_the_user_id(self):
		def replies():
			for function, args in ((api.owner_reply, ("hi",)), (api.team_reply, (self.ticket, "hi"))):
				with self.subTest(function=function.__name__):
					frappe.clear_messages()
					with self.assertRaisesRegex(frappe.ValidationError, "not active on Raven") as raised:
						function(*args)
					self.assertNotIn("@", str(raised.exception) + str(frappe.local.message_log))

		with patch("gradex_agent.messaging.ack", REAL_ACK):
			for user in (OWNER, ASHA):
				frappe.db.set_value("Raven User", {"user": user}, "enabled", 0)
			replies()
			for user in (OWNER, ASHA):
				frappe.db.delete("Raven User", {"user": user})
			replies()

	def test_replies_reach_only_the_owner_or_the_tickets_user(self):
		api.team_reply(self.ticket, "try this")
		api.owner_reply("two are overdue")
		self.assertEqual(self.told, [(ASHA, "try this"), (OWNER, "two are overdue")])

	def test_a_missing_note_says_not_to_retry(self):
		self.comment.side_effect = TrelloError("500")
		with self.assertRaisesRegex(frappe.ValidationError, "Do not try again"):
			api.owner_update_card("c1", "r", list_name="Done")
		self.update_card.assert_called_once()

	def test_trello_failure_is_explained_without_details(self):
		self.open_cards.side_effect = TrelloError("GET /boards/secret: 500")
		for call in (
			api.owner_board,
			lambda: api.team_my_cards(self.ticket),
			lambda: api.team_comment_card(self.ticket, "c1", "t"),
			lambda: api.owner_comment_card("c1", "t"),
		):
			with self.assertRaisesRegex(frappe.ValidationError, "Trello") as raised:
				call()
			self.assertNotIn("secret", str(raised.exception))

	def test_owner_must_be_set_to_change_cards(self):
		frappe.db.set_single_value("Gradex Settings", "owner_user", None)
		self.assert_invalid(api.owner_update_card, "c1", "r", list_name="Done")

	def test_changes_lists_only_the_notes(self):
		note = f"{cards.AUDIT_PREFIX}\nlist: Doing -> Done\nAsked by: Asha Rao\nReason: mail a@b.com"
		found = [
			{"card_id": "c1", "card_name": "Call 9876543210", "text": note, "date": DUE},
			{"card_id": "c1", "card_name": "Quiz", "text": "Asha Rao (via Disha): hi", "date": DUE},
		]
		with patch("gradex_agent.trello.recent_comments", return_value=found) as recent:
			(change,) = api.owner_changes(3)
			since = recent.call_args.args[0]
			for days in (0, -1, 91, "x", 1.5, True, [1], None):
				self.assert_invalid(api.owner_changes, days)
		self.assertAlmostEqual(
			since, frappe.utils.now_datetime() - timedelta(days=3), delta=timedelta(minutes=1)
		)
		self.assertEqual(change["card_id"], "c1")
		self.assertEqual(change["date"], "2030-01-20 17:00")
		self.assertIn("list: Doing -> Done", change["text"])
		self.assertNotIn("@", str(change))
		self.assertNotIn("98765", str(change))

	def test_reports(self):
		with patch("gradex_agent.reports.pending_submissions", return_value=["p"]):
			self.assertEqual(api.owner_pending_submissions(), ["p"])
		with patch("gradex_agent.reports.inactive_students", return_value=["s"]) as inactive:
			self.assertEqual(api.owner_inactive_students(), ["s"])
			inactive.assert_called_once_with(14)
			self.assert_invalid(api.owner_inactive_students, "many")

	def test_summary(self):
		with patch("gradex_agent.feedback.digest", return_value=[{"id": "f1"}]):
			self.assertEqual(api.summary_feedback(), [{"id": "f1"}])
		with patch("gradex_agent.feedback.send_report") as send:
			self.assert_invalid(api.summary_report, 5)
			self.assert_invalid(api.summary_report, "t", "f1")
			self.assert_invalid(api.summary_report, "t", [1])
			send.assert_not_called()
			self.assertEqual(api.summary_report("t", ["f1"]), {"ok": True})
			send.assert_called_once_with("t", ["f1"])
