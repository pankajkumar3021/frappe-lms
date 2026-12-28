"""Where a private message to Disha goes.

The owner's go to OpenClaw's `main` agent and the team's to `team`. Anyone else's
is kept as feedback by Frappe alone: a student's words never reach OpenClaw here.
The "Inbound Enabled" switch is about OpenClaw only, so feedback is kept without it too.
"""

import hashlib
import secrets
import time

import frappe
import requests
from frappe import _
from frappe.utils import now_datetime
from rq.timeouts import JobTimeoutException

from gradex_agent import feedback, messaging, reports

TICKET_SECONDS = 30 * 60
TIMEOUT = 30
BUSY_ATTEMPTS = 4
BUSY_WAIT = 5
SORRY = "I couldn't process that just now."
NOT_AVAILABLE = (
	"Sorry, I am not available to answer messages at the moment. Nobody has been told about yours,"
	" so if you need help, please contact someone in the Gradex team directly."
)
TEXT_ONLY = "Sorry, I can only read text messages."
NO_FORWARDS = "I can't read forwarded messages. Please tell me in your own words."


class OpenClawError(Exception):
	pass


def on_message(doc, method: str | None = None) -> None:
	"""Raven Message after_insert. Whatever goes wrong here, the message must still be sent."""
	try:
		if doc.is_bot_message or doc.message_type == "System":
			return
		# The session user, not a field of the message, says who is writing.
		sender = frappe.session.user
		if not _is_chat_with_disha(doc.channel_id, sender):
			return
		frappe.enqueue(
			"gradex_agent.inbound.process",
			queue="short",
			enqueue_after_commit=True,
			message=doc.name,
			sender=sender,
		)
	except Exception:
		frappe.log_error("Disha: could not route a message")


def process(message: str, sender: str) -> None:
	"""The background job. It starts as the sender, who may be a student."""
	started_as = frappe.session.user
	# Otherwise the sender would own, and so could edit, what Disha writes back to them.
	frappe.set_user("Administrator")
	try:
		_route(message, sender)
	finally:
		frappe.set_user(started_as)


def issue_ticket(user: str) -> str:
	"""Stands for the team member in OpenClaw's calls, so that it cannot name someone else."""
	ticket = secrets.token_urlsafe(24)
	frappe.cache.set_value(_ticket_key(ticket), user, expires_in_sec=TICKET_SECONDS)
	return ticket


def user_for(ticket: str) -> str:
	user = None
	if ticket and isinstance(ticket, str):
		user = frappe.cache.get_value(_ticket_key(ticket), expires=True, use_local_cache=False)
	if not user:
		frappe.throw(_("The ticket is missing, wrong or too old."), frappe.PermissionError)
	return user


def call_openclaw(agent_id: str, message: str, session_key: str) -> None:
	"""Hand a message to an agent. It answers later, through api.py."""
	url = (frappe.db.get_single_value("Gradex Settings", "openclaw_url") or "").strip().rstrip("/")
	token = str(frappe.conf.get("openclaw_hook_token") or "").strip()
	if not url or not token:
		raise OpenClawError("OpenClaw is not set up.")
	for attempt in range(BUSY_ATTEMPTS):
		if attempt:
			time.sleep(BUSY_WAIT)
		try:
			response = requests.post(
				f"{url}/hooks/agent",
				headers={"Authorization": f"Bearer {token}"},
				json={
					"message": message,
					"agentId": agent_id,
					"sessionMode": "persistent",
					"sessionKey": session_key,
					"deliver": False,
					# With the default, "now", a failed run starts another one, with the error as its message.
					"wakeMode": "next-heartbeat",
				},
				timeout=TIMEOUT,
				allow_redirects=False,
			)
		except (requests.RequestException, ValueError) as e:
			# Not tried again: the message may have arrived, and would be handled twice.
			# from None: the original can quote the header, token included.
			raise OpenClawError(type(e).__name__) from None
		# 503: the conversation is busy with an earlier message, and this one was dropped after 15 seconds.
		if response.status_code != 503:
			break
	if response.status_code not in range(200, 300):
		raise OpenClawError(f"OpenClaw answered {response.status_code}")


def request_weekly_summary() -> None:
	"""Monday 08:00. If it fails, feedback.fallback_report sends the report at 08:30."""
	if not frappe.db.get_single_value("Gradex Settings", "inbound_enabled"):
		return
	try:
		call_openclaw(
			"summary",
			"Write this week's feedback summary: call summary_feedback, then summary_report.",
			# A new conversation each week, so that it does not collect students' messages.
			f"hook:gradex:summary:{now_datetime().date()}",
		)
	except OpenClawError as e:
		frappe.log_error("Disha: could not ask for the weekly summary", str(e))


def _is_chat_with_disha(channel_id: str, sender: str) -> bool:
	fields = ["is_direct_message", "is_dm_thread", "dm_user_1", "dm_user_2"]
	channel = frappe.db.get_value("Raven Channel", channel_id, fields, as_dict=True)
	if channel and channel.is_dm_thread:
		# A thread is named after the message it hangs from.
		parent = frappe.db.get_value("Raven Message", channel_id, "channel_id")
		channel = frappe.db.get_value("Raven Channel", parent, fields, as_dict=True)
	if not channel or not channel.is_direct_message:
		return False
	disha = frappe.db.get_value("Raven Bot", messaging.BOT_NAME, "raven_user")
	writer = frappe.db.get_value("Raven User", {"user": sender})
	return bool(disha and writer) and {channel.dm_user_1, channel.dm_user_2} == {disha, writer}


def _route(message: str, sender: str) -> None:
	settings = frappe.get_single("Gradex Settings")
	found = frappe.db.get_value("Raven Message", message, ["text", "is_forwarded"], as_dict=True)
	if not found:
		return  # deleted meanwhile
	is_owner = sender == settings.owner_user
	if not is_owner and sender not in [row.user for row in settings.team]:
		feedback.capture(sender, found.text)
		return

	# Read now, not when the message was queued.
	if not settings.inbound_enabled:
		feedback.attempt("say that Disha is not available", messaging.ack, sender, NOT_AVAILABLE)
		return
	if found.is_forwarded:
		# Someone else's words, perhaps a student's. An agent would take them for the sender's.
		feedback.attempt("answer a forwarded message", messaging.ack, sender, NO_FORWARDS)
		return
	text = feedback.plain_text(found.text)
	if not text:
		feedback.attempt("answer a message without text", messaging.ack, sender, TEXT_ONLY)
		return
	name = full_name(sender)
	# Not the user id, which is an email address.
	conversation = hashlib.sha256(sender.encode()).hexdigest()[:16]
	# A new one each day. OpenClaw's own daily reset keeps the last few messages in view.
	conversation = f"{conversation}:{now_datetime().date()}"
	try:
		if is_owner:
			call_openclaw("main", f"[raven] {reports.redact(text)}", f"hook:gradex:owner:{conversation}")
		else:
			call_openclaw(
				"team",
				f"[raven] Ticket: {issue_ticket(sender)}\nFrom: {name}\nMessage:\n{reports.redact(text)}",
				f"hook:gradex:team:{conversation}",
			)
	except JobTimeoutException:
		raise
	except Exception as e:
		# The text of the message stays out of the log.
		frappe.log_error("Disha: could not pass a message to OpenClaw", f"{type(e).__name__}: {e}")
		feedback.attempt("tell the sender", messaging.ack, sender, SORRY)
		if not is_owner:
			lines = [f"I couldn't process a message from {name}:", *feedback.quoted(text)]
			feedback.attempt("tell the owner", feedback.tell_owner, lines)


def full_name(user: str) -> str:
	"""On one line, and without contact details."""
	name = feedback.one_line(reports.redact(frappe.db.get_value("User", user, "full_name")))
	return name or "a team member"


def _ticket_key(ticket: str) -> str:
	return f"gradex_ticket:{ticket}"
