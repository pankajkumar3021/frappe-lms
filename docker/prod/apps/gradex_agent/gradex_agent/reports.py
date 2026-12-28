"""Read-only LMS reports. Names only: no email, phone or user id (they may reach an AI model)."""

import re
import unicodedata

import frappe
from frappe.utils import now_datetime

# Any word with an "@" in it: an email, a user id, or a mention.
_AT_WORD = re.compile(r"(?<!\S)\S*@\S*")
# The spaces in "name @ school.com", so that it is one word again.
_SPACED_AT = re.compile(r"(?<![ \t])[ \t]*@[ \t]*(?=[\w-]+\.\w)")
# Seven or more digits, however they are spaced or punctuated, even over two lines.
_PHONE = re.compile(r"(?<!\d)\+?\(?\d(?:[\s().,/_\-\u2010-\u2015\u2212]{0,3}\d){6,}")

# A date such as 2030-01-27, 2030-01-27T17:00 or 27/01/2030, on its own.
_DATE = re.compile(
	r"(?<![\w@.+/-])"
	r"(?:20\d\d([-/.])(?:0?[1-9]|1[0-2])\1(?:0?[1-9]|[12]\d|3[01])(?:T\d\d:\d\d(?::\d\d)?)?"
	r"|(?:0?[1-9]|[12]\d|3[01])([-/.])(?:0?[1-9]|1[0-2])\2(?:20)?\d\d)"
	r"(?![\w@/-])"
)

# A school year such as 2026-27 or 2026-2027, on its own. redact checks that the years follow each other.
_YEARS = re.compile(r"(?<![\w@.+/-])(20\d\d)[-/\u2010-\u2015](20\d\d|\d\d)(?![\w@/-])")
_YEAR = re.compile(r"20[0-3]\d")
# An Indian mobile number.
_MOBILE = re.compile(r"(?:0|91)?[6-9]\d{9}")


def scrub(text: str) -> str:
	"""The text without emails, user ids and phone numbers."""
	return _scrub(text, lambda match: "[removed]")


def _scrub(text: str, replace_digits) -> str:
	# Full-width digits and "@" become the plain ones first.
	text = unicodedata.normalize("NFKC", text)
	text = _AT_WORD.sub(_without_at, _SPACED_AT.sub("@", text))
	return _PHONE.sub(replace_digits, text)


def redact(text: str) -> str:
	"""Like scrub, but dates, school years and lists of small numbers stay.

	For tasks, where these tell one card from another, and never for students' words.
	"""
	text = text or ""
	years = [m for m in _YEARS.finditer(text) if (int(m[1]) + 1 - int(m[2])) % 100 == 0]
	parts, end = [], 0
	for kept in sorted([*_DATE.finditer(text), *years], key=re.Match.start):
		parts += [_scrub(text[end : kept.start()], _unless_a_phone), kept.group()]
		end = kept.end()
	return "".join([*parts, _scrub(text[end:], _unless_a_phone)])


def _unless_a_phone(match: re.Match) -> str:
	"""Phones have a "+", ten digits like a mobile's, or a group of three or more that is not a year."""
	groups = re.findall(r"\d+", match[0])
	is_phone = (
		match[0].startswith("+")
		or _MOBILE.fullmatch("".join(groups))
		or any(len(group) >= 3 and not _YEAR.fullmatch(group) for group in groups)
	)
	return "[removed]" if is_phone else match[0]


def _without_at(match: re.Match) -> str:
	word = match.group()
	# "@Asha" is a mention of a name, not an address.
	if word.startswith("@") and "@" not in word[1:] and not re.search(r"\.\w", word):
		return word[1:]
	return "[removed]"


def batches_of(user: str) -> str:
	"""The titles of the batches the user is enrolled in."""
	batches = frappe.get_all("LMS Batch Enrollment", filters={"member": user}, pluck="batch")
	return ", ".join(
		frappe.get_all("LMS Batch", filters={"name": ["in", batches]}, pluck="title", order_by="title asc")
		if batches
		else []
	)


def pending_submissions() -> list[dict]:
	"""Assignments of each batch with the enrolled students who have not submitted."""
	found = []
	for batch, title, students in _classes():
		assignments = frappe.get_all(
			"LMS Assessment",
			filters={"parenttype": "LMS Batch", "parent": batch, "assessment_type": "LMS Assignment"},
			pluck="assessment_name",
			order_by="idx asc",
		)
		for assignment in assignments:
			submitted = set(
				frappe.get_all(
					"LMS Assignment Submission", filters={"assignment": assignment}, pluck="member"
				)
			)
			pending = [scrub(s.full_name or "") for s in students if s.name not in submitted]
			if pending:
				found.append(
					{
						"class_name": title,
						"assignment_title": frappe.db.get_value("LMS Assignment", assignment, "title"),
						"student_names": pending,
					}
				)
	return found


def inactive_students(days: int = 14) -> list[dict]:
	"""Enrolled students not seen for `days` days, longest first."""
	now = now_datetime()
	found = {}  # user -> row
	for _batch, title, students in _classes():
		for student in students:
			# Someone who never signed in has been away since the account was made.
			away = (now - (student.last_active or student.creation)).days
			if away < days:
				continue
			if student.name in found:
				found[student.name]["class_name"] += f", {title}"
			else:
				found[student.name] = {
					"name": scrub(student.full_name or ""),
					"class_name": title,
					"days_inactive": away,
				}
	return sorted(found.values(), key=lambda row: -row["days_inactive"])


def _classes():
	"""Each batch with students: its name, title and enabled students."""
	for batch in frappe.get_all("LMS Batch", fields=["name", "title"], order_by="title asc"):
		members = frappe.get_all("LMS Batch Enrollment", filters={"batch": batch.name}, pluck="member")
		if not members:
			continue
		students = frappe.get_all(
			"User",
			filters={"name": ["in", members], "enabled": 1},
			fields=["name", "full_name", "last_active", "creation"],
			order_by="full_name asc",
		)
		yield batch.name, batch.title, students
