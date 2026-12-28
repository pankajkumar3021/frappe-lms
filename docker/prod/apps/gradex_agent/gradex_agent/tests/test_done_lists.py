from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from gradex_agent import install, trello
from gradex_agent.patches import set_backlog_lists, use_board_done_lists

# The real board's lists.
LISTS = ["Inbox", "Grooming", "In Progress", "Completed", "Cancelled"]


class TestDoneLists(IntegrationTestCase):
	def set_done_lists(self, value):
		frappe.db.set_single_value("Gradex Settings", "done_lists", value)

	def done_lists(self):
		return frappe.db.get_single_value("Gradex Settings", "done_lists", cache=False)

	def test_default_treats_completed_and_cancelled_cards_as_done(self):
		meta = frappe.get_meta("Gradex Settings")
		self.set_done_lists(meta.get_field("done_lists").default)
		frappe.db.set_single_value("Gradex Settings", "backlog_lists", meta.get_field("backlog_lists").default)
		cards = [
			{"id": name, "name": name, "shortUrl": "", "idList": name, "idMembers": [], "due": None,
			 "dueComplete": False}
			for name in LISTS
		]
		with (
			patch.object(trello, "list_names", return_value={name: name for name in LISTS}),
			patch.object(trello, "_board_id", return_value="board"),
			patch.object(trello, "_request", return_value=cards),
		):
			found = trello.open_cards()
		self.assertEqual([c.list_name for c in found if c.done], ["Completed", "Cancelled"])
		self.assertEqual([c.list_name for c in found if c.backlog], ["Inbox", "Grooming"])

	def backlog_lists(self):
		return frappe.db.get_single_value("Gradex Settings", "backlog_lists", cache=False)

	def test_migrate_and_install_fill_in_the_backlog_lists(self):
		for update in (set_backlog_lists.execute, install.after_install):
			frappe.db.delete("Singles", {"doctype": "Gradex Settings", "field": "backlog_lists"})
			update()
			self.assertEqual(self.backlog_lists(), "Inbox\nGrooming")
			frappe.db.set_single_value("Gradex Settings", "backlog_lists", "Ideas")
			update()
			self.assertEqual(self.backlog_lists(), "Ideas")

	def test_no_backlog_lists_is_a_choice(self):
		frappe.db.set_single_value("Gradex Settings", "backlog_lists", "")
		set_backlog_lists.execute()
		self.assertEqual(self.backlog_lists(), "")

	def test_old_or_empty_setting_is_replaced(self):
		for old in ("Done", " done\n", "", None):
			for update in (use_board_done_lists.execute, install.use_board_done_lists):
				self.set_done_lists(old)
				update()
				self.assertEqual(self.done_lists(), "Completed\nCancelled", repr(old))

	def test_setting_chosen_by_the_owner_is_kept(self):
		self.set_done_lists("Shipped, Done")
		use_board_done_lists.execute()
		self.assertEqual(self.done_lists(), "Shipped, Done")

	def test_install_sets_the_done_lists(self):
		self.set_done_lists("Done")
		install.after_install()
		self.assertEqual(self.done_lists(), "Completed\nCancelled")
