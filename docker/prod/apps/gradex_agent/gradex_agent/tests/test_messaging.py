import frappe
from frappe.tests import IntegrationTestCase

from gradex_agent import install, messaging
from gradex_agent.tests.utils import make_user, setup_settings

OWNER = "gradex-owner@example.com"
TEAM = "gradex-team@example.com"
STUDENT = "gradex-student@example.com"


class TestMessaging(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for email in (OWNER, TEAM, STUDENT):
			make_user(email)

	def setUp(self):
		setup_settings(OWNER, [TEAM])

	def recipient(self, message: str) -> list[str]:
		channel = frappe.db.get_value("Raven Message", message, "channel_id")
		members = frappe.get_all("Raven Channel Member", {"channel_id": channel}, pluck="user_id")
		return sorted(m for m in members if m != messaging.BOT_NAME)

	def test_dm_to_team_member_is_a_bot_message(self):
		m = frappe.get_doc("Raven Message", messaging.dm(TEAM, "a <b> c"))
		self.assertEqual(m.is_bot_message, 1)
		self.assertEqual(m.bot, "Disha · Gradex Assistant")
		self.assertIn("a &lt;b&gt; c", m.text)
		self.assertEqual(self.recipient(m.name), [TEAM])

	def test_dm_keeps_line_breaks(self):
		m = frappe.get_doc("Raven Message", messaging.dm(TEAM, "one\ntwo"))
		self.assertIn("one<br>two", m.text)

	def test_dm_refuses_someone_not_listed(self):
		self.assertRaises(frappe.PermissionError, messaging.dm, STUDENT, "hi")

	def test_ack_reaches_someone_not_listed(self):
		self.assertEqual(self.recipient(messaging.ack(STUDENT, "thanks")), [STUDENT])

	def test_tell_owner(self):
		self.assertEqual(self.recipient(messaging.tell_owner("hi")), [OWNER])

	def test_tell_owner_without_an_owner_raises(self):
		setup_settings(None, [TEAM])
		self.assertRaises(frappe.PermissionError, messaging.tell_owner, "hi")

	def test_unsent_message_raises(self):
		frappe.db.set_value("Raven User", {"user": TEAM}, "enabled", 0)
		self.addCleanup(frappe.db.set_value, "Raven User", {"user": TEAM}, "enabled", 1)
		self.assertRaises(frappe.ValidationError, messaging.dm, TEAM, "hi")

	def test_once(self):
		self.assertTrue(messaging.once("test:k1"))
		self.assertFalse(messaging.once("test:k1"))

	def test_first_message_works_for_the_agent_user(self):
		"""It has no Raven role, and may be the first to write to someone."""
		install.make_agent_user()
		newcomer = make_user("gradex-newcomer@example.com")
		setup_settings(OWNER, [newcomer])
		self.assertIsNone(frappe.get_doc("Raven Bot", messaging.BOT_NAME).get_dm_channel_id(newcomer))
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user(install.AGENT_USER)
		self.assertNotIn("Raven User", frappe.get_roles())
		message = messaging.dm(newcomer, "hi")
		self.assertEqual(self.recipient(message), [newcomer])
