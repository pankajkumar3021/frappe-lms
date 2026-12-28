"""What Disha may do to cards (spec 8.8). Disha never deletes or archives one.

`actor` is the Frappe user who asked. Who may ask for what is the caller's job
(see assert_owns). Every change is written on the card, where people read it, so
people appear by full name only.

create, update, add_comment, tick_item, mark_blocked and clear_blocked commit once Trello has
taken the change, because a rollback could not take it back. That commits the
caller's earlier writes too. A call that is refused, fails or changes nothing
does not commit. my_cards, board and assert_owns never commit.

The note goes on the card straight after the change. What Disha remembers about
the card is saved after that, and a failure there is logged, not raised: the
change has been made, and an error would invite a second try.
"""

import re
from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

import frappe
from frappe import _
from frappe.utils import get_datetime, get_system_timezone, now_datetime

from gradex_agent import progress, trello

AUDIT_PREFIX = "Change by Disha"
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Trello refuses a comment over 16,384 characters. These leave room for the rest of the note.
MAX_NAME = 500
MAX_REASON = 1000
MAX_COMMENT = 15000


class AuditError(trello.TrelloError):
	"""The change was made but not noted on the card. Do not repeat the change."""

	def __init__(self, card_id: str):
		super().__init__(_("The change was made, but the note about it could not be added to the card."))
		self.card_id = card_id


def my_cards(user: str) -> list[dict]:
	"""The user's open cards, in the order of the 09:00 reminder."""
	mine = _member_ids(user)
	if not mine:
		return []
	return _describe([c for c in trello.open_cards() if not c.done and mine & set(c.member_ids)])


def board() -> list[dict]:
	"""Every card on the board that is not archived, done ones included."""
	return _describe(trello.open_cards())


def assert_owns(user: str, card_id: str) -> None:
	mine = _member_ids(user)
	if not mine or not any(c.id == card_id and mine & set(c.member_ids) for c in trello.open_cards()):
		frappe.throw(_("That is not one of your cards."), frappe.PermissionError)


def create(name: str, list_name: str, assignee_users: list[str], due, actor: str, reason: str) -> str:
	name = _limit(_clean(_required(name, _("A card needs a name."))), MAX_NAME)
	reason = _reason(reason)
	member_ids = _resolve(assignee_users or [])
	due = _due(due)
	list_name = _list_name(list_name)

	changes = [
		("card", None, name),
		("list", None, list_name),
		("assignees", None, _names(member_ids)),
		("due date", None, _when(due)),
	]
	note = _note(actor, reason, changes)

	card_id = trello.create_card(name, list_name, member_ids, due)
	card = trello.Card(card_id, name, "", list_name, member_ids, due, False)
	_after_change(card_id, note, lambda: _save(card, _new_state(card_id), now_datetime()))
	return card_id


def update(
	card_id: str, actor: str, reason: str, *, due=None, assignee_users=None, list_name=None
) -> None:
	"""Change only what is given. An empty assignee_users unassigns everyone."""
	reason = _reason(reason)
	member_ids = None if assignee_users is None else _resolve(assignee_users)
	due = _due(due)
	card = find_card(card_id)

	wanted, changes = {}, []
	if due and due != card.due:
		wanted["due"] = due
		changes.append(("due date", _when(card.due), _when(due)))
	if member_ids is not None:
		# Disha's own membership of a card is not an assignment, so it stays.
		disha = _disha()
		member_ids = [m for m in card.member_ids if m == disha] + member_ids
		if set(member_ids) != set(card.member_ids):
			wanted["member_ids"] = member_ids
			changes.append(("assignees", _names(card.member_ids), _names(member_ids)))
	if list_name is not None:
		list_name = _list_name(list_name)
		if list_name != card.list_name:
			wanted["list_name"] = list_name
			changes.append(("list", card.list_name, list_name))
	if not wanted:
		return

	note = _note(actor, reason, changes)
	trello.update_card(card_id, **wanted)

	def record():
		now = now_datetime()
		# `card` is as it was before, so its old date is observed first and counts as the original.
		state = _state(card, now)
		if "member_ids" in wanted:
			progress.unblock(state)
		if wanted.keys() & {"due", "list_name"} and _is_assignee(actor, card):
			progress.unblock(state)
			state.last_progress_at = now
		elif "list_name" in wanted and card.backlog:
			state.last_progress_at = now  # nobody was expected to work on it until now
		after = {key: wanted[key] for key in ("due", "member_ids") if key in wanted}
		_save(replace(card, **after), state, now)

	_after_change(card_id, note, record)


def add_comment(card_id: str, text: str, actor: str) -> None:
	text = _limit(_clean(_required(text, _("The comment is empty."))), MAX_COMMENT)
	card = find_card(card_id)
	trello.comment(card_id, f"{_name(actor)} (via Disha): {text}")
	_after_change(card_id, None, lambda: _record_progress(card, actor))


def tick_item(card_id: str, check_item_id: str, actor: str, reason: str) -> None:
	reason = _reason(reason)
	card = find_card(card_id)
	items = [item for group in trello.checklists(card_id) for item in group["checkItems"]]
	item = next((i for i in items if i["id"] == check_item_id), None)
	if not item:
		frappe.throw(_("That card has no such checklist item."))
	if item["state"] == "complete":
		return

	# The item's name was typed on Trello, so it can be any length.
	what = f"checklist item '{_clean(item['name'])[:MAX_NAME]}'"
	note = _note(actor, reason, [(what, "not done", "done")])
	trello.tick(card_id, check_item_id)
	_after_change(card_id, note, lambda: _record_progress(card, actor))


def mark_blocked(card_id: str, reason: str, actor: str) -> None:
	"""Note on the card, and remember, that it is stuck.

	The block ends when an assignee does something on the card, here or on Trello, when
	the assignees change, or with clear_blocked.
	"""
	reason = _reason(reason)
	card = find_card(card_id)
	now = now_datetime()
	state = _state(card, now)
	if state.blocked_reason == reason:
		# Nothing new for the card, but what the assignee did before now no longer ends the block.
		progress.block(_people(card), state, reason, now)
		_after_change(card_id, None, lambda: state.save(ignore_permissions=True))
		return

	# The note is the only change on Trello, so if it fails nothing is recorded.
	trello.comment(card_id, _note(actor, reason, [("blocked", state.blocked_reason, reason)]))
	progress.block(_people(card), state, reason, now)
	_after_change(card_id, None, lambda: state.save(ignore_permissions=True))


def clear_blocked(card_id: str, reason: str, actor: str) -> None:
	reason = _reason(reason)
	card = find_card(card_id)
	state = _state(card, now_datetime())
	if not state.blocked_reason:
		frappe.throw(_("That card is not marked blocked."))
	trello.comment(card_id, _note(actor, reason, [("blocked", state.blocked_reason, None)]))
	progress.unblock(state)
	_after_change(card_id, None, lambda: state.save(ignore_permissions=True))


def _team() -> dict[str, str]:
	"""Trello member id to Frappe user, for the team."""
	disha = _disha()
	rows = frappe.get_single("Gradex Settings").team
	members = {(row.trello_member_id or "").strip(): row.user for row in rows}
	return {member: user for member, user in members.items() if member and member != disha}


def _disha() -> str:
	return (frappe.db.get_single_value("Gradex Settings", "disha_member_id") or "").strip()


def _member_ids(user: str) -> set[str]:
	return {member for member, team_user in _team().items() if team_user == user}


def _is_assignee(user: str, card) -> bool:
	return bool(_member_ids(user) & set(card.member_ids))


def _people(card):
	"""The card without Disha, whose membership is not an assignment."""
	disha = _disha()
	return replace(card, member_ids=[m for m in card.member_ids if m != disha])


def _resolve(users: list[str]) -> list[str]:
	"""Trello member ids for team users. Anyone else is refused."""
	by_user = {user: member for member, user in _team().items()}
	if any(user not in by_user for user in users):
		frappe.throw(_("Cards can only be assigned to team members who have a Trello member id."))
	return [by_user[user] for user in dict.fromkeys(users)]


def find_card(card_id: str):
	"""A card on our board. Nothing else may be written to."""
	card = next((c for c in trello.open_cards() if c.id == card_id), None)
	if not card:
		frappe.throw(_("That card is not on the board."))
	return card


def _list_name(wanted: str) -> str:
	"""The board's own spelling of the list."""
	for name in trello.list_names().values():
		if name.strip().casefold() == (wanted or "").strip().casefold():
			return name
	frappe.throw(_("The board has no list called {0}.").format(wanted))


def _due(value: datetime | str | None) -> datetime | None:
	"""Naive site time. Only ISO dates: a guess at "Friday" could set the wrong one."""
	if value in (None, ""):
		return None
	if isinstance(value, str):
		try:
			value = datetime.fromisoformat(value.strip())
		except ValueError:
			frappe.throw(_("Give the due date as YYYY-MM-DD HH:MM."))
	if value.tzinfo:
		value = value.astimezone(ZoneInfo(get_system_timezone())).replace(tzinfo=None)
	# Trello keeps milliseconds, so a finer date would later look like another move.
	return value.replace(microsecond=0)


def _new_state(card_id: str):
	state = frappe.new_doc("Gradex Card State")
	state.card_id = card_id
	return state


def _state(card, now: datetime):
	"""The card's state, having observed the card as it is now. Not saved."""
	activity = None
	if frappe.db.exists("Gradex Card State", card.id):
		state = frappe.get_doc("Gradex Card State", card.id)
	else:
		state = _new_state(card.id)
		# Otherwise a long-quiet card would look as if it had just been worked on.
		try:
			activity = trello.human_activity(card.id)
		except trello.TrelloError:
			frappe.log_error(f"Cards: could not read activity of card {card.id}")
	progress.observe(_people(card), state, activity, now)
	return state


def _save(card, state, now: datetime) -> None:
	progress.observe(_people(card), state, None, now)
	state.save(ignore_permissions=True)


def _record_progress(card, actor: str) -> None:
	"""A comment or tick by an assignee ends "blocked" and restarts the idle clock."""
	if not _is_assignee(actor, card):
		return
	now = now_datetime()
	state = _state(card, now)
	progress.unblock(state)
	state.last_progress_at = now
	state.save(ignore_permissions=True)


def _note(actor: str, reason: str, changes: list[tuple]) -> str:
	lines = [f"{what}: {old or 'none'} -> {new or 'none'}" for what, old, new in changes]
	return "\n".join([AUDIT_PREFIX, *lines, f"Asked by: {_name(actor)}", f"Reason: {reason}"])


def _after_change(card_id: str, note: str | None, record) -> None:
	"""Note the change on the card, then remember it here. Trello already has the change."""
	try:
		if note:
			_audit(card_id, note)
	finally:
		frappe.db.savepoint("card_state")
		try:
			record()
		except Exception:
			frappe.db.rollback(save_point="card_state")
			frappe.log_error(f"Cards: could not save the state of card {card_id}")
		frappe.db.commit()


def _audit(card_id: str, note: str) -> None:
	try:
		trello.comment(card_id, note)
	except trello.TrelloError:
		# Keep the text, so the note can still be added by hand.
		frappe.log_error(f"Cards: could not add the note to card {card_id}", note)
		raise AuditError(card_id) from None


def _required(value: str, message: str) -> str:
	value = (value or "").strip()
	if not value:
		frappe.throw(message)
	return value


def _reason(value: str) -> str:
	# One line, so that it cannot pass for another line of the note.
	value = " ".join(_required(value, _("Say why, for the note on the card.")).split())
	return _limit(_clean(value), MAX_REASON)


def _limit(value: str, limit: int) -> str:
	if len(value) > limit:
		frappe.throw(_("That is too long. Use {0} characters at most.").format(limit))
	return value


def _name(user: str) -> str:
	"""A full name, never an email or user id."""
	full_name = user and frappe.db.get_value("User", user, "full_name")
	return full_name if full_name and "@" not in full_name else "a team member"


def _names(member_ids: list[str]) -> str:
	team, disha = _team(), _disha()
	return ", ".join(
		_name(team[m]) if m in team else "someone not on the team list" for m in member_ids if m != disha
	)


def _clean(text: str) -> str:
	"""Replace email addresses with the person's name, if they have one here."""
	return EMAIL.sub(
		lambda match: _name(match[0]) if frappe.db.exists("User", match[0]) else "[email]", text or ""
	)


def _when(value) -> str | None:
	# get_datetime(None) would be now.
	return f"{get_datetime(value):%d %b %Y %H:%M}" if value else None


def _iso(value) -> str | None:
	return f"{get_datetime(value):%Y-%m-%d %H:%M}" if value else None


def _describe(cards: list) -> list[dict]:
	"""Cards as plain data with names only: these are sent to an AI model."""
	if not cards:
		return []
	now = now_datetime()
	cards = sorted(cards, key=lambda card: progress.order(card, now))
	team, disha = _team(), _disha()
	checklists = trello.board_checklists()
	states = {
		row.card_id: row
		for row in frappe.get_all(
			"Gradex Card State",
			filters={"card_id": ["in", [c.id for c in cards]]},
			fields=["card_id", "original_due", "due_moves", "last_progress_at", "blocked_reason"],
		)
	}
	described = []
	for card in cards:
		state = states.get(card.id, frappe._dict())
		described.append(
			{
				"id": card.id,
				"name": _clean(card.name),
				"url": card.url,
				"list": _clean(card.list_name),
				"assignees": [
					_name(team[m]) if m in team else "someone not on the team list"
					for m in card.member_ids
					if m != disha
				],
				"due": _iso(card.due),
				"done": card.done,
				"original_due": _iso(state.original_due),
				"due_moves": state.due_moves or 0,
				"last_progress_at": _iso(state.last_progress_at),
				"blocked_reason": _clean(state.blocked_reason) or None,
				"checklists": [
					{
						"name": _clean(group["name"]),
						"items": [
							{"id": i["id"], "name": _clean(i["name"]), "done": i["state"] == "complete"}
							for i in group["checkItems"]
						],
					}
					for group in checklists.get(card.id, [])
				],
			}
		)
	return described
