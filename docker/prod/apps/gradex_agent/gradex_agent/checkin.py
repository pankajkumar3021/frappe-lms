"""The Sunday 18:00 job: one anonymous poll per subject in each class channel."""

from datetime import datetime, timedelta

import frappe
from frappe.utils import now_datetime
from rq.timeouts import JobTimeoutException

from gradex_agent import messaging

QUESTION_END = ": how clear was this week's teaching?"
OPTIONS = ["Very clear", "Mostly clear", "Some parts were unclear", "I could not follow"]
POLL_DAYS = 3
FOLLOW_UP = (
	"To tell us more, send a private message to Disha. Disha is Gradex's automated assistant;"
	" the Gradex team reads what you write, with your name."
)


def run(now: datetime | None = None) -> None:
	settings = frappe.get_single("Gradex Settings")
	if not settings.checkin_enabled:
		return
	now = now or now_datetime()
	# A retry or a late job belongs to the Sunday before it, not to the ISO week it runs in.
	sunday = now - timedelta(days=(now.weekday() + 1) % 7)
	year, week, _weekday = sunday.isocalendar()

	channels = {}  # channel -> subject -> its first row
	for row in settings.class_subjects:
		channels.setdefault(row.channel, {}).setdefault(row.subject, row)

	sent, failed = [], []
	for channel, rows in channels.items():
		name = frappe.db.get_value("Raven Channel", channel, "channel_name") or channel
		frappe.db.savepoint("checkin_channel")
		try:
			if not messaging.once(f"checkin:{year}-{week}:{channel}"):
				continue
			_send(channel, list(rows.values()), now + timedelta(days=POLL_DAYS))
		except JobTimeoutException:
			raise
		except Exception:
			# Drops the key with the half-sent check-in, so a re-run sends the channel whole.
			frappe.db.rollback(save_point="checkin_channel")
			frappe.log_error(f"Check-in: could not send to channel {channel}")
			failed.append(name)
		else:
			# A later failure must not take back what students have seen.
			frappe.db.commit()
			sent.append(name)
	_tell_owner(sent, failed)


def results(since: datetime) -> list[dict]:
	"""Vote counts of the check-in polls posted since then. Never who voted."""
	bot = frappe.db.get_value("Raven Bot", messaging.BOT_NAME, "raven_user")
	messages = frappe.get_all(
		"Raven Message",
		filters={"message_type": "Poll", "bot": bot, "creation": [">=", since]},
		fields=["channel_id", "poll_id", "creation"],
		order_by="creation asc",
	)
	found = []
	for message in messages:
		poll = frappe.get_doc("Raven Poll", message.poll_id)
		if not poll.question.endswith(QUESTION_END):
			continue
		found.append(
			{
				"date": f"{message.creation:%Y-%m-%d}",
				"channel_name": frappe.db.get_value("Raven Channel", message.channel_id, "channel_name"),
				"subject": poll.question.removesuffix(QUESTION_END),
				"counts": {option.option: option.votes or 0 for option in poll.options},
			}
		)
	return found


def _send(channel: str, rows: list, end_date: datetime) -> None:
	for row in rows:
		messaging.poll(channel, f"{row.subject}{QUESTION_END}", OPTIONS, end_date)
	teachers = ", ".join(f"{row.subject}: {row.teacher_name}" for row in rows if row.teacher_name)
	doubt = f" Have a doubt? Message your teacher: {teachers}" if teachers else ""
	messaging.post(channel, FOLLOW_UP + doubt)


def _tell_owner(sent: list[str], failed: list[str]) -> None:
	lines = []
	if sent:
		lines.append(f"Weekly check-in sent: {', '.join(sent)}.")
	if failed:
		lines.append(f"Weekly check-in failed: {', '.join(failed)}.")
	if not lines:
		return
	try:
		messaging.tell_owner("\n".join(lines))
	except JobTimeoutException:
		raise
	except Exception:
		frappe.log_error("Check-in: could not tell the owner")
		return
	frappe.db.commit()
