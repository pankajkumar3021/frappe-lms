"""The only code that sends Raven messages."""

from datetime import datetime

import frappe
from frappe import _
from frappe.utils import escape_html, now_datetime

BOT_NAME = "Disha · Gradex Assistant"


def dm(user: str, text: str) -> str:
	"""Send plain text to the owner or a team member."""
	settings = frappe.get_single("Gradex Settings")
	if not user or user not in [settings.owner_user, *(member.user for member in settings.team)]:
		frappe.throw(_("Disha can only message the owner and the team."), frappe.PermissionError)
	return ack(user, text)


def ack(user: str, text: str) -> str:
	"""Like dm, for any Raven user. Only for replying to someone who wrote to Disha."""
	if not open_dm(user):
		# No user id here: the error can reach an AI model, and Raven's own would name them.
		frappe.throw(_("They are not active on Raven, so the message was not sent."))
	return frappe.get_doc("Raven Bot", BOT_NAME).send_direct_message(user, _html(text))


def open_dm(user: str) -> str | None:
	"""The private chat of Disha and the user, made if need be. None if they are not active on Raven.

	The bot can make it too, but only when the session user has a Raven role, and
	OpenClaw's user has none.
	"""
	bot = frappe.get_doc("Raven Bot", BOT_NAME)
	raven_user = frappe.db.get_value("Raven User", {"user": user, "enabled": 1})
	if not raven_user:
		return None
	if channel := bot.get_dm_channel_id(user):
		return channel
	channel = frappe.get_doc(
		{
			"doctype": "Raven Channel",
			"channel_name": f"{raven_user} _ {bot.raven_user}",
			"is_direct_message": 1,
		}
	)
	channel.flags.is_created_by_bot = True
	return channel.insert(ignore_permissions=True).name


def post(channel_id: str, text: str) -> str:
	"""Send plain text to a class channel, as Disha."""
	return _join(channel_id).send_message(channel_id, _html(text))


def poll(channel_id: str, question: str, options: list[str], end_date: datetime) -> str:
	"""Post an anonymous, single-choice poll to a class channel, as Disha. Returns the poll."""
	bot = _join(channel_id)
	# As raven.api.raven_poll.create_poll, but sent by the bot.
	doc = frappe.get_doc(
		{
			"doctype": "Raven Poll",
			"question": question,
			"is_anonymous": 1,
			"end_date": end_date,
			"options": [{"option": option} for option in options],
		}
	).insert(ignore_permissions=True)
	content = "".join(f"{i}. {option}\n" for i, option in enumerate(options, 1))
	frappe.get_doc(
		{
			"doctype": "Raven Message",
			"channel_id": channel_id,
			"text": "",
			"content": f"{question}\n{content}",
			"message_type": "Poll",
			"poll_id": doc.name,
			"is_bot_message": 1,
			"bot": bot.raven_user,
		}
	).insert(ignore_permissions=True)
	return doc.name


def _join(channel_id: str):
	"""The bot, made a member of the channel."""
	bot = frappe.get_doc("Raven Bot", BOT_NAME)
	bot.add_to_channel(channel_id)
	return bot


def _html(text: str) -> str:
	return escape_html(text).replace("\n", "<br>")


def tell_owner(text: str) -> str:
	return dm(frappe.db.get_single_value("Gradex Settings", "owner_user"), text)


def once(key: str) -> bool:
	"""True the first time only for a key."""
	try:
		frappe.get_doc({"doctype": "Gradex Send Log", "key": key, "sent_at": now_datetime()}).insert(
			ignore_permissions=True
		)
	except frappe.DuplicateEntryError:
		return False
	return True
