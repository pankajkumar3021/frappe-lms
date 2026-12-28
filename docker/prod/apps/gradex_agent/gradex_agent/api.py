"""Every endpoint OpenClaw can reach (see gate.py).

The caller is an AI model that has read untrusted text, so nothing it sends is
trusted. Arguments are declared `Any` and checked here, because Frappe's own type
errors reach the caller without an explanation. People come and go by full name
only: no email address, phone number or user id is accepted or returned.

`owner_*` act for the owner. `team_*` act for the member their ticket was issued to,
and only on that member's cards. OpenClaw's tool lists keep its agents apart; the
three groups share one user here.
"""

from contextlib import contextmanager
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import frappe
from frappe import _
from frappe.utils import now_datetime

from gradex_agent import cards, checkin, feedback, inbound, messaging, reports, trello
from gradex_agent.install import AGENT_ROLE

DUE_TIME = time(18, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
MAX_DAYS = 90
MAX_REPLY = 8000


@frappe.whitelist(methods=["POST"])
def owner_board() -> list[dict]:
	_agent_only()
	with _trello():
		return _redacted(cards.board())


@frappe.whitelist(methods=["POST"])
def owner_create_card(
	name: Any = None, list_name: Any = None, reason: Any = None, assignee_users: Any = None, due: Any = None
) -> dict:
	_agent_only()
	values = {
		"name": _text(name, "name"),
		"list_name": _text(list_name, "list_name"),
		"reason": _text(reason, "reason"),
		"assignee_users": _users(assignee_users) or [],
		"due": _due(due),
	}
	with _trello(changing=True):
		card_id = cards.create(actor=_owner(), **values)
	return {"ok": True, "card_id": card_id}


@frappe.whitelist(methods=["POST"])
def owner_update_card(
	card_id: Any = None, reason: Any = None, due: Any = None, assignee_users: Any = None, list_name: Any = None
) -> dict:
	_agent_only()
	return _update(_owner(), card_id, reason, due, assignee_users, list_name)


@frappe.whitelist(methods=["POST"])
def owner_comment_card(card_id: Any = None, text: Any = None) -> dict:
	_agent_only()
	return _comment(_owner(), card_id, text)


@frappe.whitelist(methods=["POST"])
def owner_tick_item(card_id: Any = None, check_item_id: Any = None, reason: Any = None) -> dict:
	_agent_only()
	return _tick(_owner(), card_id, check_item_id, reason)


@frappe.whitelist(methods=["POST"])
def owner_unblock_card(card_id: Any = None, reason: Any = None) -> dict:
	_agent_only()
	card_id, reason = _text(card_id, "card_id"), _text(reason, "reason")
	with _trello(changing=True):
		cards.clear_blocked(card_id, reason, _owner())
	return {"ok": True}


@frappe.whitelist(methods=["POST"])
def owner_changes(days: Any = 7) -> list[dict]:
	"""Disha's notes on the cards from the last `days` days, newest first."""
	_agent_only()
	since = now_datetime() - timedelta(days=_days(days))
	with _trello():
		found = trello.recent_comments(since)
	return [
		{
			"card_id": comment["card_id"],
			"card_name": reports.redact(comment["card_name"]),
			"text": reports.redact(comment["text"]),
			"date": f"{comment['date']:%Y-%m-%d %H:%M}",
		}
		for comment in found
		if comment["text"].startswith(cards.AUDIT_PREFIX)
	]


@frappe.whitelist(methods=["POST"])
def owner_pending_submissions() -> list[dict]:
	_agent_only()
	return reports.pending_submissions()


@frappe.whitelist(methods=["POST"])
def owner_inactive_students(days: Any = 14) -> list[dict]:
	_agent_only()
	return reports.inactive_students(_days(days))


@frappe.whitelist(methods=["POST"])
def owner_checkin_results(days: Any = 7) -> list[dict]:
	"""Vote counts of the check-in polls from the last `days` days. Never who voted."""
	_agent_only()
	return checkin.results(now_datetime() - timedelta(days=_days(days)))


@frappe.whitelist(methods=["POST"])
def owner_reply(text: Any = None) -> dict:
	_agent_only()
	messaging.tell_owner(_text(text, "text", MAX_REPLY))
	return {"ok": True}


@frappe.whitelist(methods=["POST"])
def team_my_cards(ticket: Any = None) -> list[dict]:
	user = _member(ticket)
	with _trello():
		return _redacted(cards.my_cards(user))


@frappe.whitelist(methods=["POST"])
def team_update_card(
	ticket: Any = None,
	card_id: Any = None,
	reason: Any = None,
	due: Any = None,
	assignee_users: Any = None,
	list_name: Any = None,
) -> dict:
	user = _member(ticket, card_id)
	_refuse_ticket(ticket, reason, due, assignee_users, list_name)
	return _update(user, card_id, reason, due, assignee_users, list_name)


@frappe.whitelist(methods=["POST"])
def team_comment_card(ticket: Any = None, card_id: Any = None, text: Any = None) -> dict:
	user = _member(ticket, card_id)
	_refuse_ticket(ticket, text)
	return _comment(user, card_id, text)


@frappe.whitelist(methods=["POST"])
def team_tick_item(
	ticket: Any = None, card_id: Any = None, check_item_id: Any = None, reason: Any = None
) -> dict:
	user = _member(ticket, card_id)
	_refuse_ticket(ticket, check_item_id, reason)
	return _tick(user, card_id, check_item_id, reason)


@frappe.whitelist(methods=["POST"])
def team_reply(ticket: Any = None, text: Any = None) -> dict:
	user = _member(ticket)
	_refuse_ticket(ticket, text)
	messaging.dm(user, _text(text, "text", MAX_REPLY))
	return {"ok": True}


@frappe.whitelist(methods=["POST"])
def team_escalate(ticket: Any = None, card_id: Any = None, reason: Any = None) -> dict:
	"""Mark the card blocked and tell the owner at once, though only once per card and day."""
	user = _member(ticket, card_id)
	_refuse_ticket(ticket, reason)
	reason = _text(reason, "reason")
	with _trello():
		card = cards.find_card(card_id)
	with _trello(changing=True):
		# No other card action may follow: any other change by the assignee would clear the block.
		cards.mark_blocked(card_id, reason, user)
	return {"ok": True, "note": f"The card is marked blocked {_tell_owner_blocked(card, user, reason)}"}


@frappe.whitelist(methods=["POST"])
def summary_feedback() -> list[dict]:
	_agent_only()
	return feedback.digest()


@frappe.whitelist(methods=["POST"])
def summary_report(themes: Any = None, concern_ids: Any = None) -> dict:
	_agent_only()
	if themes is not None and not isinstance(themes, str):
		_invalid(_("themes must be text."))
	if concern_ids is not None and not _is_text_list(concern_ids):
		_invalid(_("concern_ids must be a list of message ids."))
	feedback.send_report(themes or "", concern_ids or [])
	return {"ok": True}


def _agent_only() -> None:
	if AGENT_ROLE not in frappe.get_roles():
		frappe.throw(_("Only OpenClaw can use this."), frappe.PermissionError)


def _member(ticket: Any, *card_id: Any) -> str:
	"""The team member the ticket stands for. With a card id, only if the card is theirs."""
	_agent_only()
	user = inbound.user_for(ticket)
	# They may have left the team since the ticket was issued.
	if user not in _team():
		frappe.throw(_("The ticket is not for a team member."), frappe.PermissionError)
	if card_id:
		with _trello():
			cards.assert_owns(user, card_id[0])
	return user


def _team() -> list[str]:
	return [row.user for row in frappe.get_single("Gradex Settings").team]


def _refuse_ticket(ticket: str, *values: Any) -> None:
	"""The ticket must not end up on a card or in a chat."""
	if any(ticket in str(value) for value in values):
		_invalid(_("Do not write the ticket in any text."))


def _tell_owner_blocked(card: trello.Card, user: str, reason: str) -> str:
	"""Returns what happened, for the note. The block is already committed and stays either way."""
	told = []

	def send():
		if messaging.once(f"escalate:{now_datetime().date()}:{card.id}"):
			lines = [f"{inbound.full_name(user)} needs help with a card:", feedback.one_line(card.name), card.url]
			messaging.tell_owner("\n".join([*lines, *feedback.quoted(reason)]))
			told.append(True)

	sent = feedback.attempt("tell the owner about a blocked card", send)
	# What Frappe says about a used key or a failed send would confuse the caller of a call that worked.
	frappe.clear_messages()
	if not sent:
		return "but the owner could not be told just now."
	return "and the owner has been told." if told else "and the owner was already told about this card today."


def _owner() -> str:
	owner = frappe.db.get_single_value("Gradex Settings", "owner_user")
	if not owner:
		_invalid(_("No owner is set in Gradex Settings."))
	return owner


def _update(actor: str, card_id: Any, reason: Any, due: Any, assignee_users: Any, list_name: Any) -> dict:
	card_id, reason = _text(card_id, "card_id"), _text(reason, "reason")
	changes = {
		"due": _due(due),
		"assignee_users": _users(assignee_users),
		"list_name": None if list_name is None else _text(list_name, "list_name"),
	}
	if all(value is None for value in changes.values()):
		_invalid(_("Nothing to change. Give due, assignee_users or list_name."))
	with _trello(changing=True):
		cards.update(card_id, actor, reason, **changes)
	return {"ok": True}


def _comment(actor: str, card_id: Any, text: Any) -> dict:
	card_id, text = _text(card_id, "card_id"), _text(text, "text")
	with _trello(changing=True):
		cards.add_comment(card_id, text, actor)
	return {"ok": True}


def _tick(actor: str, card_id: Any, check_item_id: Any, reason: Any) -> dict:
	card_id, check_item_id = _text(card_id, "card_id"), _text(check_item_id, "check_item_id")
	reason = _text(reason, "reason")
	with _trello(changing=True):
		cards.tick_item(card_id, check_item_id, actor, reason)
	return {"ok": True}


def _invalid(message: str) -> None:
	frappe.throw(message, frappe.ValidationError)


def _text(value: Any, field: str, limit: int | None = None) -> str:
	if not isinstance(value, str) or not value.strip():
		_invalid(_("{0} must be text, and not empty.").format(field))
	if limit and len(value) > limit:
		_invalid(_("{0} is too long. Use {1} characters at most.").format(field, limit))
	return value


def _is_text_list(value: Any) -> bool:
	return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _days(value: Any) -> int:
	# A bool is an int too.
	if type(value) is not int or not 1 <= value <= MAX_DAYS:
		_invalid(_("days must be a whole number from 1 to {0}.").format(MAX_DAYS))
	return value


def _due(value: Any) -> datetime | str | None:
	"""None is "not given". A date alone means 18:00 that day."""
	if value is None:
		return None
	value = _text(value, "due").strip()
	try:
		day = date.fromisoformat(value)
	except ValueError:
		return value  # it has a time, or cards.py refuses it
	return datetime.combine(day, DUE_TIME)


def _users(names: Any) -> list[str] | None:
	"""Team users by full name. None is "not given"; only a real empty list means nobody."""
	if names is None:
		return None
	if not _is_text_list(names):
		_invalid(_("assignee_users must be a list of full names."))
	people = {}
	for user in set(_team()):
		people.setdefault(_key(_full_name(user)), []).append(user)
	people.pop("", None)
	users = []
	for name in names:
		found = people.get(_key(name), [])
		if not found:
			_invalid(_("No team member is called {0}. Use the full name.").format(reports.redact(name)))
		if len(found) > 1:
			_invalid(_("More than one team member is called {0}.").format(reports.redact(name)))
		users += found
	return users


def _full_name(user: str) -> str:
	"""As the cards show it: cards.py hides a name that is an email address."""
	name = frappe.db.get_value("User", user, "full_name") or ""
	return "" if "@" in name else reports.redact(name)


def _key(name: str) -> str:
	return " ".join(name.split()).casefold()


def _redacted(found: list[dict]) -> list[dict]:
	"""Cards, with contact details taken out of everything people typed."""
	for card in found:
		for field in ("name", "list", "blocked_reason"):
			card[field] = card[field] and reports.redact(card[field])
		card["assignees"] = [reports.redact(name) for name in card["assignees"]]
		for checklist in card["checklists"]:
			checklist["name"] = reports.redact(checklist["name"])
			for item in checklist["items"]:
				item["name"] = reports.redact(item["name"])
	return found


@contextmanager
def _trello(changing: bool = False):
	"""Trello's errors, as something the model can act on."""
	try:
		yield
	except cards.AuditError:
		_invalid(
			_("The change was made, but the note about it could not be added to the card. Do not try again.")
		)
	except trello.TrelloError as e:
		# Deferred, because the error below rolls this request back.
		frappe.log_error("Disha: Trello failed during an API call", str(e), defer_insert=True)
		if changing:
			_invalid(_("Trello did not confirm the change. Look at the card before trying again."))
		_invalid(_("Trello could not be read just now. Nothing was changed."))
