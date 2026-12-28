import frappe

from gradex_agent.messaging import BOT_NAME

AGENT_ROLE = "OpenClaw Agent"
AGENT_USER = "openclaw@mygradex.com"
# The board's lists for cards that need no more work.
DONE_LISTS = "Completed\nCancelled"
# Its lists for ideas that nobody has to be working on yet.
BACKLOG_LISTS = "Inbox\nGrooming"


def after_install():
	if not frappe.db.exists("Raven Bot", BOT_NAME):
		frappe.get_doc({"doctype": "Raven Bot", "bot_name": BOT_NAME, "is_ai_bot": 0}).insert(
			ignore_permissions=True
		)
	make_agent_user()
	use_board_done_lists()
	set_backlog_lists()


def use_board_done_lists():
	"""Replace the first default, which matched no list on the board. Any other value is the owner's."""
	value = frappe.db.get_single_value("Gradex Settings", "done_lists", cache=False)
	if (value or "").strip().casefold() in ("", "done"):
		frappe.db.set_single_value("Gradex Settings", "done_lists", DONE_LISTS)


def set_backlog_lists():
	"""A new field's default does not reach settings that were saved before. An empty value is the owner's choice."""
	if not frappe.db.count("Singles", {"doctype": "Gradex Settings", "field": "backlog_lists"}):
		frappe.db.set_single_value("Gradex Settings", "backlog_lists", BACKLOG_LISTS)


def make_agent_user():
	"""OpenClaw's user: no desk, no Raven, and no role but its own. Also runs on every migrate."""
	if not frappe.db.exists("Role", AGENT_ROLE):
		frappe.get_doc({"doctype": "Role", "role_name": AGENT_ROLE, "desk_access": 0}).insert(
			ignore_permissions=True
		)
	if not frappe.db.exists("User", AGENT_USER):
		frappe.get_doc(
			{
				"doctype": "User",
				"email": AGENT_USER,
				"first_name": "OpenClaw",
				"user_type": "Website User",
				"send_welcome_email": 0,
			}
		).insert(ignore_permissions=True)
	user = frappe.get_doc("User", AGENT_USER)
	# LMS gives every new user its student role.
	if [row.role for row in user.roles] != [AGENT_ROLE]:
		user.set("roles", [{"role": AGENT_ROLE}])
		user.save(ignore_permissions=True)
