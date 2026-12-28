import traceback
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import frappe
import requests
from frappe.tests import IntegrationTestCase

from gradex_agent import trello

DISHA = "disha-member"
BOARD_URL = "https://trello.com/b/d9USjzJE/gradex-classes"
LISTS = [{"id": "l1", "name": "To Do"}, {"id": "l2", "name": "Done"}]


def card(**values):
	return {
		"id": "c1",
		"name": "Card",
		"shortUrl": "https://trello.com/c/abc",
		"idList": "l1",
		"idMembers": ["m1"],
		"due": None,
		"dueComplete": False,
		**values,
	}


def action(member, date, **data):
	return {"id": f"a-{date}", "idMemberCreator": member, "date": date, "data": data}


def response(body=None, status=200):
	res = MagicMock(status_code=status, ok=status < 400, text="server said no")
	res.json.return_value = body
	return res


class TestTrello(IntegrationTestCase):
	def setUp(self):
		settings = {"board_id": BOARD_URL, "disha_member_id": DISHA, "done_lists": "Done"}
		for field, value in settings.items():
			frappe.db.set_single_value("Gradex Settings", field, value)
		self.start_patch(patch.dict(frappe.conf, {"trello_key": "the-key", "trello_token": "the-token"}))
		# No test may reach Trello.
		self.request = self.start_patch(patch("requests.request"))
		self.bodies = {"/lists": LISTS}
		self.request.side_effect = self.respond

	def start_patch(self, patcher):
		mock = patcher.start()
		self.addCleanup(patcher.stop)
		return mock

	def respond(self, method, url, **kwargs):
		for suffix, body in self.bodies.items():
			if url.endswith(suffix):
				return response(body)
		return response({})

	def calls(self, method=None):
		return [c for c in self.request.call_args_list if method in (None, c.args[0])]

	def test_credentials_travel_in_header_not_url(self):
		trello.comment("c1", "x")
		args, kw = self.request.call_args
		self.assertNotIn("token", args[1] + str(kw.get("params")) + str(kw.get("json")))
		self.assertEqual(
			kw["headers"]["Authorization"], 'OAuth oauth_consumer_key="the-key", oauth_token="the-token"'
		)
		self.assertEqual(kw["timeout"], 20)

	def test_missing_credentials_raise_without_a_request(self):
		with patch.dict(frappe.conf, {"trello_token": None}):
			self.assertRaises(trello.TrelloError, trello.comment, "c1", "x")
		self.request.assert_not_called()

	def validate_headers(self, method, url, headers, **kwargs):
		"""requests' own header check, without the network."""
		requests.Request(method, url, headers=headers).prepare()
		return response({})

	def test_pasted_whitespace_around_credentials_is_ignored(self):
		self.request.side_effect = self.validate_headers
		with patch.dict(frappe.conf, {"trello_key": " the-key\r\n", "trello_token": "the-token\n"}):
			trello.comment("c1", "x")
		self.assertEqual(
			self.request.call_args.kwargs["headers"]["Authorization"],
			'OAuth oauth_consumer_key="the-key", oauth_token="the-token"',
		)

	def test_bad_credentials_never_reach_the_traceback(self):
		self.request.side_effect = self.validate_headers
		with patch.dict(frappe.conf, {"trello_key": "SECRET\nKEY", "trello_token": "SECRET\nTOKEN"}):
			with self.assertRaises(trello.TrelloError) as raised:
				trello.comment("c1", "x")
		printed = "".join(traceback.format_exception(raised.exception))
		self.assertIn("InvalidHeader", printed)
		self.assertNotIn("SECRET", printed)

	def test_board_url_or_id_works(self):
		for board in (BOARD_URL, "d9USjzJE", f" {BOARD_URL}?filter=x "):
			frappe.db.set_single_value("Gradex Settings", "board_id", board)
			trello.list_names()
			self.assertEqual(self.request.call_args.args[1], "https://api.trello.com/1/boards/d9USjzJE/lists")

	def test_missing_board_raises(self):
		frappe.db.set_single_value("Gradex Settings", "board_id", "")
		self.assertRaises(trello.TrelloError, trello.list_names)

	def test_list_names_maps_id_to_name(self):
		self.assertEqual(trello.list_names(), {"l1": "To Do", "l2": "Done"})

	def test_open_cards(self):
		self.bodies["/cards"] = [card(due="2026-12-31T20:00:00.000Z")]
		self.assertEqual(
			trello.open_cards(),
			[
				trello.Card(
					id="c1",
					name="Card",
					url="https://trello.com/c/abc",
					list_name="To Do",
					member_ids=["m1"],
					due=datetime(2027, 1, 1, 1, 30),  # site time (Asia/Kolkata), naive
					done=False,
				)
			],
		)

	def test_card_in_done_list_is_done(self):
		frappe.db.set_single_value("Gradex Settings", "done_lists", "Shipped\ndone ")
		self.bodies["/cards"] = [card(idList="l2"), card(dueComplete=True), card()]
		self.assertEqual([c.done for c in trello.open_cards()], [True, True, False])

	def test_cards_in_archived_lists_are_not_open(self):
		self.bodies["/cards"] = [card(idList="gone")]
		self.assertEqual(trello.open_cards(), [])

	def test_http_error_raises_trello_error(self):
		self.request.side_effect = None
		self.request.return_value = response(status=500)
		self.assertRaises(trello.TrelloError, trello.open_cards)

	def test_network_error_raises_trello_error(self):
		self.request.side_effect = requests.Timeout
		self.assertRaises(trello.TrelloError, trello.open_cards)

	def test_unreadable_response_raises_trello_error(self):
		self.request.side_effect = None
		res = response()
		res.json.side_effect = ValueError
		self.request.return_value = res
		self.assertRaises(trello.TrelloError, trello.open_cards)

	def test_create_card(self):
		self.bodies["/1/cards"] = {"id": "new"}
		card_id = trello.create_card("N", "to do", ["m1", "m2"], datetime(2027, 1, 1, 1, 30), desc="d")
		self.assertEqual(card_id, "new")
		[post] = self.calls("POST")
		self.assertEqual(
			post.kwargs["json"],
			{"idList": "l1", "name": "N", "desc": "d", "idMembers": "m1,m2", "due": "2026-12-31T20:00:00.000Z"},
		)

	def test_create_card_without_due_or_members(self):
		self.bodies["/1/cards"] = {"id": "new"}
		trello.create_card("N", "To Do", [], None)
		[post] = self.calls("POST")
		self.assertEqual(post.kwargs["json"], {"idList": "l1", "name": "N", "desc": ""})

	def test_unknown_list_raises_and_writes_nothing(self):
		self.assertRaises(trello.TrelloError, trello.create_card, "N", "Nope", [], None)
		self.assertRaises(trello.TrelloError, trello.update_card, "c1", list_name="Nope")
		self.assertEqual(self.calls("POST") + self.calls("PUT"), [])

	def test_update_card_sends_only_what_is_given(self):
		trello.update_card("c1", due=datetime(2026, 12, 31, 20, 0, tzinfo=UTC))
		trello.update_card("c1", member_ids=[])
		trello.update_card("c1", list_name="Done")
		self.assertEqual(
			[c.kwargs["json"] for c in self.calls("PUT")],
			[{"due": "2026-12-31T20:00:00.000Z"}, {"idMembers": ""}, {"idList": "l2"}],
		)
		self.assertEqual(self.calls("PUT")[0].args[1], "https://api.trello.com/1/cards/c1")

	def test_update_card_with_nothing_sends_nothing(self):
		trello.update_card("c1")
		self.request.assert_not_called()

	def test_comment_and_tick(self):
		trello.comment("c1", "hello")
		self.assertEqual(
			self.request.call_args.args, ("POST", "https://api.trello.com/1/cards/c1/actions/comments")
		)
		self.assertEqual(self.request.call_args.kwargs["json"], {"text": "hello"})
		trello.tick("c1", "i1")
		self.assertEqual(
			self.request.call_args.args, ("PUT", "https://api.trello.com/1/cards/c1/checkItem/i1")
		)
		self.assertEqual(self.request.call_args.kwargs["json"], {"state": "complete"})

	def test_checklists(self):
		self.bodies["/cards/c1/checklists"] = [{"id": "k1", "checkItems": []}]
		self.assertEqual(trello.checklists("c1"), [{"id": "k1", "checkItems": []}])

	def test_disha_actions_are_not_human_activity(self):
		self.bodies["/actions"] = [action(DISHA, "2026-12-20T10:00:00.000Z")]
		self.assertEqual(trello.human_activity("c1"), {})

	def test_human_activity_is_the_latest_of_each_person(self):
		self.bodies["/actions"] = [
			action(DISHA, "2026-12-22T10:00:00.000Z"),
			action("m1", "2026-12-20T10:00:00.000Z"),
			action("m1", "2026-12-19T10:00:00.000Z"),
			action("m2", "2026-12-21T10:00:00.000Z"),
		]
		self.assertEqual(
			trello.human_activity("c1"),
			{"m1": datetime(2026, 12, 20, 15, 30), "m2": datetime(2026, 12, 21, 15, 30)},
		)
		self.assertEqual(self.request.call_args.kwargs["params"]["filter"], "all")

	def test_without_disha_member_id_activity_and_comments_raise(self):
		frappe.db.set_single_value("Gradex Settings", "disha_member_id", "")
		self.assertRaises(trello.TrelloError, trello.human_activity, "c1")
		self.assertRaises(trello.TrelloError, trello.recent_comments, datetime(2026, 12, 20))

	def test_recent_comments_are_dishas_only(self):
		where = {"id": "c1", "name": "Card"}
		self.bodies["/actions"] = [
			action(DISHA, "2026-12-22T10:00:00.000Z", card=where, text="moved"),
			action("m1", "2026-12-21T10:00:00.000Z", card=where, text="mine"),
		]
		self.assertEqual(
			trello.recent_comments(datetime(2026, 12, 20, 9, 0)),
			[{"card_id": "c1", "card_name": "Card", "text": "moved", "date": datetime(2026, 12, 22, 15, 30)}],
		)
		args, kw = self.request.call_args
		self.assertEqual(args[1], "https://api.trello.com/1/boards/d9USjzJE/actions")
		self.assertEqual(
			kw["params"], {"filter": "commentCard", "since": "2026-12-20T03:30:00.000Z", "limit": 1000}
		)

	def test_recent_comments_reads_every_page(self):
		where = {"id": "c1", "name": "Card"}
		full = [action("m1", "2026-12-22T10:00:00.000Z", card=where, text="x")] * 1000
		last = [action(DISHA, "2026-12-21T10:00:00.000Z", card=where, text="old")]
		self.request.side_effect = [response(full), response(last)]
		self.assertEqual([c["text"] for c in trello.recent_comments(datetime(2026, 12, 20))], ["old"])
		self.assertEqual(self.request.call_args.kwargs["params"]["before"], full[-1]["id"])

	def test_ids_cannot_change_the_request(self):
		for bad in ("c1?closed=true", "../boards/x", "c1/x", "c1#", ""):
			self.assertRaises(trello.TrelloError, trello.update_card, bad, member_ids=[])
			self.assertRaises(trello.TrelloError, trello.comment, bad, "x")
			self.assertRaises(trello.TrelloError, trello.tick, "c1", bad)
			self.assertRaises(trello.TrelloError, trello.checklists, bad)
			self.assertRaises(trello.TrelloError, trello.human_activity, bad)
		self.request.assert_not_called()

	def test_no_delete_or_archive(self):
		self.assertFalse([n for n in dir(trello) if "delete" in n or "archive" in n])

	def test_board_checklists_are_grouped_by_card(self):
		one, two = {"id": "k1", "idCard": "c1"}, {"id": "k2", "idCard": "c1"}
		self.bodies = {"/checklists": [one, two]}
		self.assertEqual(trello.board_checklists(), {"c1": [one, two]})
		self.assertEqual(
			self.request.call_args.args[1], "https://api.trello.com/1/boards/d9USjzJE/checklists"
		)
