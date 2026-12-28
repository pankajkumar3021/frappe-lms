"""The only code that talks to Trello.

Datetimes returned here are naive, in the site time zone (Asia/Kolkata), like
frappe.utils.now_datetime(). Naive datetimes passed in are read the same way.
"""

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import frappe
import requests
from frappe import _
from frappe.utils import get_system_timezone

API = "https://api.trello.com/1"
TIMEOUT = 20
PAGE = 1000  # the most actions Trello returns at once


class TrelloError(Exception):
	pass


@dataclass
class Card:
	id: str
	name: str
	url: str
	list_name: str
	member_ids: list[str]
	due: datetime | None
	done: bool
	backlog: bool = False


def open_cards() -> list[Card]:
	"""Cards on the board that are not archived, and not in an archived list."""
	lists = list_names()
	done_lists, backlog_lists = _lists_in("done_lists"), _lists_in("backlog_lists")
	cards = _request(
		"GET",
		f"/boards/{_board_id()}/cards",
		params={"fields": "name,shortUrl,idList,idMembers,due,dueComplete"},
	)
	return [
		Card(
			id=card["id"],
			name=card["name"],
			url=card["shortUrl"],
			list_name=lists[card["idList"]],
			member_ids=card["idMembers"],
			due=_local(card["due"]),
			done=card["dueComplete"] or lists[card["idList"]].strip().casefold() in done_lists,
			backlog=lists[card["idList"]].strip().casefold() in backlog_lists,
		)
		for card in cards
		if card["idList"] in lists
	]


def _lists_in(setting: str) -> set[str]:
	names = frappe.db.get_single_value("Gradex Settings", setting) or ""
	return {name.strip().casefold() for name in re.split(r"[\n,]", names) if name.strip()}


def list_names() -> dict[str, str]:
	"""List id to list name."""
	return {row["id"]: row["name"] for row in _request("GET", f"/boards/{_board_id()}/lists")}


def create_card(
	name: str, list_name: str, member_ids: list[str], due: datetime | None, desc: str = ""
) -> str:
	card = {"idList": _list_id(list_name), "name": name, "desc": desc}
	if member_ids:
		card["idMembers"] = ",".join(member_ids)
	if due:
		card["due"] = _utc(due)
	return _request("POST", "/cards", json=card)["id"]


def update_card(
	card_id: str,
	*,
	due: datetime | None = None,
	member_ids: list[str] | None = None,
	list_name: str | None = None,
) -> None:
	"""Change only what is given. An empty member_ids unassigns everyone."""
	changes = {}
	if due is not None:
		changes["due"] = _utc(due)
	if member_ids is not None:
		changes["idMembers"] = ",".join(member_ids)
	if list_name is not None:
		changes["idList"] = _list_id(list_name)
	if changes:
		_request("PUT", f"/cards/{_id(card_id)}", json=changes)


def comment(card_id: str, text: str) -> None:
	_request("POST", f"/cards/{_id(card_id)}/actions/comments", json={"text": text})


def tick(card_id: str, check_item_id: str) -> None:
	_request("PUT", f"/cards/{_id(card_id)}/checkItem/{_id(check_item_id)}", json={"state": "complete"})


def checklists(card_id: str) -> list[dict]:
	"""Trello's checklists as they come: id, name, checkItems (id, name, state)."""
	return _request("GET", f"/cards/{_id(card_id)}/checklists")


def board_checklists() -> dict[str, list[dict]]:
	"""Card id to its checklists, for the whole board in one request."""
	grouped = {}
	for checklist in _request("GET", f"/boards/{_board_id()}/checklists"):
		grouped.setdefault(checklist["idCard"], []).append(checklist)
	return grouped


def human_activity(card_id: str) -> dict[str, datetime]:
	"""When each person other than Disha last did something on the card, by member id."""
	disha = _disha_member_id()
	actions = _request("GET", f"/cards/{_id(card_id)}/actions", params={"filter": "all", "limit": PAGE})
	latest = {}
	for action in actions:
		member, date = action["idMemberCreator"], _local(action["date"])
		if member != disha:
			latest[member] = max(date, latest.get(member, date))
	return latest


def recent_comments(since: datetime) -> list[dict]:
	"""Disha's card comments on the board since then, newest first."""
	disha = _disha_member_id()
	path = f"/boards/{_board_id()}/actions"
	params = {"filter": "commentCard", "since": _utc(since), "limit": PAGE}
	actions = page = _request("GET", path, params=params)
	while len(page) == PAGE:
		page = _request("GET", path, params={**params, "before": page[-1]["id"]})
		actions = actions + page
	return [
		{
			"card_id": a["data"]["card"]["id"],
			"card_name": a["data"]["card"]["name"],
			"text": a["data"]["text"],
			"date": _local(a["date"]),
		}
		for a in actions
		if a["idMemberCreator"] == disha
	]


def _request(method: str, path: str, **kwargs):
	# Pasted config values often carry a trailing newline, which requests rejects in a header.
	key, token = (str(frappe.conf.get(name) or "").strip() for name in ("trello_key", "trello_token"))
	if not key or not token:
		raise TrelloError(_("Trello is not set up."))
	try:
		response = requests.request(
			method,
			API + path,
			headers={"Authorization": f'OAuth oauth_consumer_key="{key}", oauth_token="{token}"'},
			timeout=TIMEOUT,
			**kwargs,
		)
		if not response.ok:
			raise TrelloError(f"{method} {path}: {response.status_code} {response.text[:200]}")
		return response.json()
	except (requests.RequestException, ValueError) as e:
		# from None: requests' own message can quote the header, key and token included.
		raise TrelloError(f"{method} {path}: {type(e).__name__}") from None


def _id(value: str) -> str:
	"""Ids go into the URL path, so nothing but letters and digits (no "?closed=true")."""
	if not re.fullmatch(r"[A-Za-z0-9]+", value or ""):
		raise TrelloError(_("Not a Trello id: {0}").format(value))
	return value


def _board_id() -> str:
	"""The setting holds the board's URL or its id."""
	value = (frappe.db.get_single_value("Gradex Settings", "board_id") or "").strip()
	url = re.search(r"trello\.com/b/([^/?#]+)", value)
	board = url.group(1) if url else value
	if not board:
		raise TrelloError(_("Board Id is not set in Gradex Settings."))
	return board


def _disha_member_id() -> str:
	member = (frappe.db.get_single_value("Gradex Settings", "disha_member_id") or "").strip()
	if not member:
		# Without it Disha's own comments would pass for progress.
		raise TrelloError(_("Disha Member Id is not set in Gradex Settings."))
	return member


def _list_id(list_name: str) -> str:
	wanted = list_name.strip().casefold()
	for list_id, name in list_names().items():
		if name.strip().casefold() == wanted:
			return list_id
	raise TrelloError(_("The board has no list called {0}.").format(list_name))


def _local(value: str | None) -> datetime | None:
	if not value:
		return None
	return datetime.fromisoformat(value).astimezone(ZoneInfo(get_system_timezone())).replace(tzinfo=None)


def _utc(value: datetime) -> str:
	if not value.tzinfo:
		value = value.replace(tzinfo=ZoneInfo(get_system_timezone()))
	return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
