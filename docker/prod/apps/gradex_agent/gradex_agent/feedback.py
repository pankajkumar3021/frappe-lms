"""Students' written feedback (spec 8.5): keep it, thank them, and report all of it to the owner.

No AI here. The text is untrusted; messaging escapes everything it sends.
"""

from datetime import datetime, time, timedelta

import frappe
from bs4 import BeautifulSoup
from frappe.utils import now_datetime
from rq.timeouts import JobTimeoutException

from gradex_agent import checkin, messaging, reports

THANKS = (
	"Thank you, your message has reached the Gradex team. If something is urgent or worries you,"
	" tell a parent or teacher now."
)
NO_TEXT = "(no text; it may be a picture or a file, see the chat)"
LINE_LIMIT = 1000
PART_LIMIT = 4000
THEMES_LIMIT = 1500


def capture(user: str, text: str) -> None:
	"""Keep a student's message (Raven HTML), then thank them and tell the owner."""
	now = now_datetime()
	record = frappe.get_doc(
		{
			"doctype": "Gradex Feedback",
			"student": user,
			"student_name": frappe.db.get_value("User", user, "full_name") or "Unknown student",
			"class_name": reports.batches_of(user) or "no class",
			"text": plain_text(text) or NO_TEXT,
			"received_at": now,
		}
	).insert(ignore_permissions=True)
	# Before any send, so that a failed one cannot take the message with it.
	frappe.db.commit()

	attempt("thank the student", _thank, user, now)
	header = f"New feedback from {one_line(record.student_name)} ({one_line(record.class_name)}):"
	attempt("tell the owner", tell_owner, [header, *quoted(record.text)])


def digest() -> list[dict]:
	"""The messages not yet reported, fit to give to an AI model."""
	return [
		{
			"id": row.name,
			"name": reports.scrub(row.student_name),
			"class_name": row.class_name,  # our own batch titles, which often carry years
			"text": reports.scrub(row.text),
		}
		for row in _unreported()
	]


def send_report(themes: str = "", concern_ids: list[str] | None = None) -> None:
	"""Send the owner the week's report, once. Every unreported message is in it, in full."""
	now = now_datetime()
	monday = now.date() - timedelta(days=now.weekday())
	messages = _unreported()
	# From the Monday before, which takes in last Sunday's check-in.
	polls = _poll_counts(datetime.combine(monday - timedelta(days=7), time()))
	if not messages and not polls:
		return

	# Both come from an AI model, so neither is trusted to have the right shape.
	wanted = [i for i in concern_ids or [] if isinstance(i, str)]
	concerns = [m for m in messages if m.name in wanted]
	others = [m for m in messages if m not in concerns]
	lines = [f"Weekly feedback report, {monday:%d %b %Y}"]
	if concerns:
		lines += ["", "Concerns (safety or wellbeing):", *_entries(concerns)]
	if themes := str(themes or "").strip():
		lines += ["", "Themes (written by AI, check against the messages):", *_themes(themes)]
	if others:
		lines += ["", "Other messages:" if concerns else "Messages:", *_entries(others)]
	if polls is None:
		lines += ["", "Note: poll counts unavailable."]
	elif polls:
		lines += ["", "Poll counts so far (polls close after 3 days):"]
		for poll in polls:
			counts = ", ".join(f"{option} {votes}" for option, votes in poll["counts"].items())
			lines.append(f"- {poll['channel_name']}, {poll['subject']}: {counts}")

	frappe.db.savepoint("feedback_report")
	try:
		if not messaging.once(f"feedback_report:{monday}"):
			return
		tell_owner(lines)
		for message in messages:
			frappe.db.set_value("Gradex Feedback", message.name, "reported", 1)
	except Exception:
		# Nothing is marked and the week stays open, so it can be sent again whole.
		frappe.db.rollback(save_point="feedback_report")
		raise
	frappe.db.commit()


def fallback_report() -> None:
	"""Monday 08:30: the report without themes, if no report has gone this week."""
	send_report()


def _poll_counts(since: datetime) -> list[dict] | None:
	"""None if they cannot be read; the messages must still reach the owner."""
	try:
		return checkin.results(since)
	except JobTimeoutException:
		raise
	except Exception:
		frappe.log_error("Feedback: could not read the poll counts")
		return None


def _themes(themes: str) -> list[str]:
	"""Marked line by line, so that AI text cannot pass for any other part of the report."""
	lines = [f"| {line}" for line in _wrapped(themes[:THEMES_LIMIT])]
	if len(themes) > THEMES_LIMIT:
		lines.append("| (themes cut)")
	return lines


def _unreported() -> list:
	return frappe.get_all(
		"Gradex Feedback",
		filters={"reported": 0},
		fields=["name", "student_name", "class_name", "text", "received_at"],
		order_by="received_at asc, creation asc",
	)


def _thank(user: str, now: datetime) -> None:
	if messaging.once(f"thanks:{now.date()}:{user}"):
		messaging.ack(user, THANKS)


def attempt(what: str, send, *args) -> bool:
	"""Send and commit. A failure is logged, and leaves no half-sent message or key behind."""
	frappe.db.savepoint("feedback_send")
	try:
		send(*args)
	except JobTimeoutException:
		raise
	except Exception:
		frappe.db.rollback(save_point="feedback_send")
		frappe.log_error(f"Disha: could not {what}")
		return False
	frappe.db.commit()
	return True


def plain_text(html: str) -> str:
	soup = BeautifulSoup(html or "", "html.parser")
	for link in soup.find_all("a", href=True):
		if link["href"] not in link.get_text():
			link.append(f" ({link['href']})")
	for line_break in soup.find_all("br"):
		line_break.replace_with("\n")
	for block in soup.find_all(["p", "div", "li", "blockquote", "pre", "tr", "h1", "h2", "h3"]):
		block.append("\n")
	return soup.get_text().replace("\xa0", " ").strip()


def one_line(text: str) -> str:
	return " ".join((text or "").split())


def _wrapped(text: str) -> list[str]:
	"""The lines of a text, none longer than LINE_LIMIT."""
	return [
		line[start : start + LINE_LIMIT]
		for line in text.splitlines()
		for start in range(0, max(len(line), 1), LINE_LIMIT)
	]


def quoted(text: str) -> list[str]:
	"""A student's words, marked so that they cannot pass for part of the report."""
	return [f"> {line}" for line in _wrapped(text)]


def _entries(messages: list) -> list[str]:
	lines = []
	for m in messages:
		who = f"{one_line(m.student_name)} ({one_line(m.class_name)})"
		lines += [f"- {who}, {m.received_at:%d %b %H:%M}:", *quoted(m.text)]
	return lines


def tell_owner(lines: list[str]) -> None:
	"""DM the owner the lines, in as many messages as they need."""
	part = ""
	for line in lines:
		if part and len(part) + 1 + len(line) > PART_LIMIT:
			messaging.tell_owner(part.strip("\n"))
			part = line
		else:
			part = f"{part}\n{line}" if part else line
	messaging.tell_owner(part.strip("\n"))
