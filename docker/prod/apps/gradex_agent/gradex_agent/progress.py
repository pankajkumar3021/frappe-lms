"""When is a card not progressing? (spec 8.8)

`card` is a trello.Card and `state` its Gradex Card State. Nothing here saves or
sends; the caller does. Datetimes are naive site time.
"""

from datetime import datetime, timedelta

from frappe.utils import get_datetime

DUE_SOON = timedelta(days=3)
IDLE_DUE_SOON = timedelta(days=2)
IDLE_OTHERWISE = timedelta(days=7)
REPEAT_DAYS = 3
# Normal for a card in a backlog list.
BACKLOG_SKIPS = {"idle", "no_assignee", "no_due"}


def order(card, now: datetime) -> tuple:
	"""The one order for lists of cards: overdue, then by date, then undated, then done."""
	return card.done, not (card.due and card.due < now), card.due or datetime.max


def observe(card, state, human_activity: dict[str, datetime] | None, now: datetime) -> None:
	"""Record what the card shows today. Call before stall_reasons, then save the state.

	`human_activity` is trello.human_activity's answer, or None if it is not known.
	Disha must not be among the card's members.
	"""
	human_activity = human_activity or {}
	if state.blocked_reason and _block_is_over(card, state, human_activity):
		unblock(state)

	if card.due:
		if not state.original_due:
			state.original_due = card.due
		if state.last_due and get_datetime(state.last_due) != card.due:
			state.due_moves = (state.due_moves or 0) + 1
		# Kept when the date is removed, so that setting another one still counts as a move.
		state.last_due = card.due

	seen = [get_datetime(t) for t in (state.last_progress_at, *human_activity.values()) if t]
	# A card nobody has touched yet starts its idle clock when Disha first sees it.
	state.last_progress_at = max(seen, default=now)


def block(card, state, reason: str, now: datetime) -> None:
	state.blocked_reason, state.blocked_at, state.blocked_members = reason, now, _members(card)


def unblock(state) -> None:
	state.blocked_reason = state.blocked_at = state.blocked_members = None


def _block_is_over(card, state, human_activity: dict[str, datetime]) -> bool:
	"""It is someone else's card now, or an assignee has worked on it since."""
	if not state.blocked_at:
		return False
	if (state.blocked_members or "") != _members(card):
		return True
	since = get_datetime(state.blocked_at)
	return any(m in human_activity and human_activity[m] > since for m in card.member_ids)


def _members(card) -> str:
	return ",".join(sorted(card.member_ids))


def stall_reasons(card, state, now: datetime) -> list[str]:
	if card.done:
		return []
	original = state.original_due and get_datetime(state.original_due)
	quiet_limit = IDLE_DUE_SOON if card.due and card.due - now <= DUE_SOON else IDLE_OTHERWISE
	checks = {
		"overdue": any(due and due < now for due in (card.due, original)),
		"idle": state.last_progress_at and now - get_datetime(state.last_progress_at) >= quiet_limit,
		"blocked": state.blocked_reason,
		"moved_twice": (state.due_moves or 0) >= 2,
		"no_assignee": not card.member_ids,
		"no_due": not card.due,
	}
	return [
		reason
		for reason, applies in checks.items()
		if applies and not (card.backlog and reason in BACKLOG_SKIPS)
	]


def signature(reasons: list[str]) -> str:
	"""What to store in reported_signature once the owner has been told."""
	return ",".join(sorted(reasons))


def should_report(reasons: list[str], state, now: datetime) -> bool:
	"""Tell the owner when the reasons differ from last time, or again after 3 days."""
	if not reasons:
		return False
	if signature(reasons) != state.reported_signature or not state.reported_at:
		return True
	# Calendar days: a daily job that starts a second early must not slip to day 4.
	return (now.date() - get_datetime(state.reported_at).date()).days >= REPEAT_DAYS
