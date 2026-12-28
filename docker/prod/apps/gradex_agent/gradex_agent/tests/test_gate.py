import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import set_request

from gradex_agent import api, gate, install
from gradex_agent.tests.utils import make_user

STUDENT = "gradex-student@example.com"
BOARD = "/api/method/gradex_agent.api.owner_board"


class TestGate(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		install.make_agent_user()
		make_user(STUDENT)

	def setUp(self):
		self.addCleanup(setattr, frappe.local, "request", getattr(frappe.local, "request", None))
		self.addCleanup(frappe.set_user, "Administrator")

	def check(self, path, method="POST", user=install.AGENT_USER, **form):
		frappe.set_user(user)
		set_request(method=method, path=path)
		frappe.local.form_dict = frappe._dict(form)
		gate.check()

	def assert_refused(self, path, method="POST", **form):
		with self.subTest(path=path, method=method, form=form):
			self.assertRaises(frappe.PermissionError, self.check, path, method, **form)

	def test_agent_user_has_only_its_role(self):
		user = frappe.get_doc("User", install.AGENT_USER)
		self.assertEqual([row.role for row in user.roles], ["OpenClaw Agent"])
		self.assertEqual(user.user_type, "Website User")
		self.assertFalse(frappe.db.exists("Raven User", {"user": install.AGENT_USER}))
		self.assertEqual(frappe.db.get_value("Role", "OpenClaw Agent", "desk_access"), 0)

	def test_setup_takes_away_roles_added_later(self):
		frappe.get_doc("User", install.AGENT_USER).add_roles("LMS Student")
		install.make_agent_user()
		self.test_agent_user_has_only_its_role()

	def test_every_endpoint_is_allowed(self):
		names = {path.rsplit(".", 1)[1] for path in gate.allowed_paths()}
		self.assertEqual(
			names,
			{
				"owner_board",
				"owner_create_card",
				"owner_update_card",
				"owner_comment_card",
				"owner_tick_item",
				"owner_unblock_card",
				"owner_checkin_results",
				"owner_changes",
				"owner_pending_submissions",
				"owner_inactive_students",
				"owner_reply",
				"team_my_cards",
				"team_update_card",
				"team_comment_card",
				"team_tick_item",
				"team_reply",
				"team_escalate",
				"summary_feedback",
				"summary_report",
			},
		)
		for name in names:
			self.check(f"/api/method/gradex_agent.api.{name}")
			self.assertIn(getattr(api, name), frappe.whitelisted)

	def test_everything_else_is_refused(self):
		for path in (
			"/",
			"/app",
			"/raven",
			"/files/x.png",
			"/private/files/x.pdf",
			"/backups/x.sql.gz",
			"/api/resource/User",
			"/api/v1/resource/User",
			"/api/v2/document/User",
			"/api/v2/mcp",
			"/api/method/frappe.client.get_list",
			"/api/method/frappe.realtime.get_user_info",
			"/api/method/login",
			"/api/method/upload_file",
			"/api/v1/method/gradex_agent.api.owner_board",
			"/api/v2/method/gradex_agent.api.owner_board",
			"/api/method/gradex_agent.api.",
			"/api/method/gradex_agent.api.frappe",
			"/api/method/gradex_agent.api.frappe.client.get_list",
			"/api/method/gradex_agent.api.cards.update",
			"/api/method/gradex_agent.api._text",
			"/api/method/gradex_agent.apix.owner_board",
			"/api/method/gradex_agent.inbound.call_openclaw",
			f"{BOARD}/",
			f"{BOARD}/../frappe.client.get_list",
			f"/{BOARD}",
			f"{BOARD} ",
			BOARD.upper(),
		):
			self.assert_refused(path)

	def test_only_post_is_allowed(self):
		for method in ("GET", "HEAD", "PUT", "DELETE", "OPTIONS", "PATCH"):
			self.assert_refused(BOARD, method)

	def test_cmd_is_refused_on_an_allowed_path(self):
		self.assert_refused(BOARD, cmd="frappe.client.get_list")
		self.assert_refused(BOARD, cmd="")

	def test_other_users_are_not_affected(self):
		for user in (STUDENT, "Guest", "Administrator"):
			self.check("/api/resource/User", user=user)
			self.check("/", "GET", user=user, cmd="x")
