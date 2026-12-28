"""The 09:00 job (spec 8.8): remind each member, and tell the owner what is not progressing."""

from dataclasses import replace
from datetime import datetime
from time import monotonic

import frappe
from frappe.utils import get_fullname, now_datetime
from rq.timeouts import JobTimeoutException

from gradex_agent import messaging, progress, trello

REASONS = {
	"overdue": "overdue",
	"idle": "no recent progress",
	"blocked": "blocked",
	"moved_twice": "due date moved twice",
	"no_assignee": "no assignee",
	"no_due": "no due date",
}
# Trello is asked about each card, for up to 20 seconds, and the job is killed after 300.
MAX_FAILURES = 3
MAX_SECONDS = 150
MAX_NAMES = 3
MAX_ITEM = 100


def run(now: datetime | None = None) -> None:
	settings = frappe.get_single("Gradex Settings")
	if not settings.standup_enabled:
		return
	now = now or now_datetime()
	owner_key = f"standup:{now.date()}:owner"
	try:
		cards = trello.open_cards()
	except trello.TrelloError:
		frappe.log_error("Standup: could not read Trello")
		_send(owner_key, messaging.tell_owner, "I couldn't read Trello today.")
		return

	disha = (settings.disha_member_id or "").strip()
	cards = [replace(card, member_ids=[m for m in card.member_ids if m != disha]) for card in cards]
	cards.sort(key=lambda card: progress.order(card, now))
	members = {row.trello_member_id.strip(): row.user for row in settings.team if row.trello_member_id}
	failed = _remind(cards, members, now)
	_tell_owner(owner_key, cards, members, failed, now)


def _remind(cards: list, members: dict[str, str], now: datetime) -> list[str]:
	"""DM each member their open cards. Returns the users it could not reach."""
	failed = []
	checklists = _checklists()
	for user in dict.fromkeys(members.values()):
		mine = [c for c in cards if not c.done and any(members.get(m) == user for m in c.member_ids)]
		if not mine:
			continue
		lines = [_reminder_line(c, now, checklists.get(c.id, [])) for c in mine]
		text = "\n".join(
			["Good morning. Your tasks today:", *lines, "Do you need any help? Just reply here."]
		)
		sent = _send(f"standup:{now.date()}:{user}", messaging.dm, user, text)
		if sent:
			# A later failure must not take back a delivered message or its key.
			frappe.db.commit()
		elif sent is False:
			failed.append(user)
	return failed


def _checklists() -> dict[str, list[dict]]:
	"""The next task is an extra: reminders still go out if Trello will not give the checklists."""
	try:
		return trello.board_checklists()
	except trello.TrelloError:
		frappe.log_error("Standup: could not read Trello checklists")
		return {}


def _reminder_line(card, now: datetime, checklists: list[dict]) -> str:
	if not card.due:
		line = f"- {card.name} - no due date"
	else:
		overdue = " (OVERDUE)" if card.due < now else ""
		line = f"- {card.name} - due {card.due:%d %b}{overdue}"
	item = _next_item(checklists)
	return f"{line}, next: {item}" if item else line


def _next_item(checklists: list[dict]) -> str:
	"""The first unticked checklist item, in the order the card shows them."""
	for checklist in sorted(checklists, key=lambda c: c["pos"]):
		for item in sorted(checklist["checkItems"], key=lambda i: i["pos"]):
			if item["state"] != "complete":
				return " ".join(item["name"].split())[:MAX_ITEM]
	return ""


def _tell_owner(key: str, cards: list, members: dict, failed: list[str], now: datetime) -> None:
	lines, reported, unchecked = [], [], []
	started, failures, stopped = monotonic(), 0, False
	for card in cards:
		if not (card.done or stopped):
			stopped = failures >= MAX_FAILURES or monotonic() - started > MAX_SECONDS
		frappe.db.savepoint("standup_card")
		try:
			state, reasons, checked = _check(card, now, ask=not stopped)
			line = None
			# Unread activity neither raises nor repeats an idle alert, but hides no other reason.
			heard = reasons if checked else [r for r in reasons if r != "idle"]
			if heard and progress.should_report(reasons, state, now):
				line = _owner_line(card, state, heard, members)
			elif checked and not reasons:
				state.reported_signature = state.reported_at = None
			state.save(ignore_permissions=True)
			frappe.db.commit()
		except JobTimeoutException:
			raise
		except Exception:
			frappe.db.rollback(save_point="standup_card")
			frappe.log_error(f"Standup: could not check card {card.id}")
			unchecked.append(card.name)
			continue
		if not card.done:
			failures = 0 if checked else failures + 1
		if not checked:
			unchecked.append(card.name)
		if line:
			lines.append(line)
			reported.append((state, reasons))

	parts = ["Cards not progressing:", *lines] if lines else []
	if failed:
		parts.append("I couldn't send today's reminder to: " + ", ".join(map(get_fullname, failed)))
	strangers = _new_strangers(cards, members, now)
	if strangers:
		parts.append("Not on the team list, so they get no reminders:")
		parts += [f"- Trello member {m}, on: {_some(names)}" for m, names in strangers.items()]
	if stopped:
		parts.append(
			"Trello stopped answering or was too slow, so I stopped checking."
			" I don't know the recent activity on: " + ", ".join(unchecked)
		)
	elif unchecked:
		parts.append("I couldn't check recent activity on: " + ", ".join(unchecked))
	if parts and _send(key, messaging.tell_owner, "\n".join(parts)):
		for state, reasons in reported:
			state.reported_signature = progress.signature(reasons)
			state.reported_at = now
			state.save(ignore_permissions=True)
		for member in strangers:
			_mark_told(member, now)
		# Only now, so the message and the "reported" marks land together.
		frappe.db.commit()


def _new_strangers(cards: list, members: dict, now: datetime) -> dict[str, list[str]]:
	"""Assignees not on the team list, with their cards. Each is repeated only after REPEAT_DAYS."""
	found = {}
	for card in cards:
		for member in card.member_ids:
			if not card.done and member not in members:
				found.setdefault(member, []).append(card.name)
	if not found:
		return {}
	told = frappe.get_all(
		"Gradex Send Log",
		filters={"key": ["in", [_told_key(m) for m in found]]},
		fields=["key", "sent_at"],
	)
	recent = {row.key for row in told if (now.date() - row.sent_at.date()).days < progress.REPEAT_DAYS}
	return {member: names for member, names in found.items() if _told_key(member) not in recent}


def _told_key(member: str) -> str:
	return f"unlisted:{member}"


def _mark_told(member: str, now: datetime) -> None:
	messaging.once(_told_key(member))
	frappe.db.set_value("Gradex Send Log", _told_key(member), "sent_at", now)


def _some(names: list[str]) -> str:
	more = len(names) - MAX_NAMES
	return ", ".join(names[:MAX_NAMES]) + (f" and {more} more" if more > 0 else "")


def _check(card, now: datetime, ask: bool):
	"""Observe one card. Returns its state, its reasons, and whether its activity is known.

	Without `ask`, Trello is not asked for the activity.
	"""
	if frappe.db.exists("Gradex Card State", card.id):
		state = frappe.get_doc("Gradex Card State", card.id)
	else:
		state = frappe.new_doc("Gradex Card State")
		state.card_id = card.id

	activity, checked = None, ask or card.done
	if ask and not card.done:
		try:
			activity = trello.human_activity(card.id)
		except trello.TrelloError:
			frappe.log_error(f"Standup: could not read activity of card {card.id}")
			checked = False

	progress.observe(card, state, activity, now)
	reasons = progress.stall_reasons(card, state, now)
	# Silence we could not verify is not idleness: keep only what the owner already heard.
	if not checked and "idle" in reasons and "idle" not in (state.reported_signature or "").split(","):
		reasons.remove("idle")
	return state, reasons, checked


def _owner_line(card, state, reasons: list[str], members: dict) -> str:
	assignees = [
		get_fullname(members[m]) if m in members else f"unlisted Trello member {m}" for m in card.member_ids
	]
	texts = [
		f"blocked ({' '.join(state.blocked_reason.split())})" if r == "blocked" else REASONS[r]
		for r in reasons
	]
	return f"- {card.name} ({', '.join(assignees) or 'no one'}): {', '.join(texts)} {card.url}"


def _send(key: str, send, *args) -> bool | None:
	"""Send once per key. True: sent. None: already sent. False: failed, and may be retried."""
	frappe.db.savepoint("standup_send")
	if not messaging.once(key):
		return None
	try:
		send(*args)
	except JobTimeoutException:
		raise
	except Exception:
		# Drops the key, and anything half sent, with it.
		frappe.db.rollback(save_point="standup_send")
		frappe.log_error(f"Standup: could not send {key}")
		return False
	return True
