"""The sections of the monthly paper for each class, kept as LMS Exam Split rows."""

import re

import frappe

# Which subjects each stream does not take.
STREAM_DROPS = {"PCM": "Biology", "PCB": "Maths"}
MARKS_PER_SECTION = 25

_SPLIT = {
	("Under Class 5",): ("English", "Maths", "General Knowledge"),
	("Class 5", "Class 6", "Class 7", "Class 8"): ("English", "Maths", "Science", "General Knowledge"),
	("Class 9", "Class 10"): ("English", "Maths", "Science", "Social Science"),
	("Class 11", "Class 12"): ("Maths", "Physics", "Chemistry", "Biology"),
}

_TITLE = re.compile(r"^(Under Class 5|Class (?:[5-9]|1[0-2]))(?!\d)(?:\s+(PCM|PCB))?")


def class_from_title(title: str) -> tuple[str, str]:
	"""(class_level, stream) read from a batch title such as "Class 11 PCB (2026-27) · Motipur"."""
	match = _TITLE.match(title or "")
	return (match.group(1), match.group(2) or "") if match else ("", "")


def seed_exam_split() -> None:
	"""Add the standard split for any class that has no rows. An edited split is left alone."""
	for classes, subjects in _SPLIT.items():
		for class_level in classes:
			if frappe.db.exists("LMS Exam Split", {"class_level": class_level}):
				continue
			for subject in subjects:
				frappe.get_doc(
					{
						"doctype": "LMS Exam Split",
						"class_level": class_level,
						"subject": subject,
						"max_marks": MARKS_PER_SECTION,
					}
				).insert(ignore_permissions=True)


def default_sections(batch: str) -> list[dict]:
	"""The monthly sections for a batch, or none if the batch has no class."""
	found = frappe.db.get_value("LMS Batch", batch, ["class_level", "stream"], as_dict=True)
	if not found or not found.class_level:
		return []
	rows = frappe.get_all(
		"LMS Exam Split",
		filters={"class_level": found.class_level},
		fields=["subject", "max_marks"],
		order_by="creation asc, name asc",
	)
	dropped = STREAM_DROPS.get(found.stream)
	return [{"subject": r.subject, "max_marks": r.max_marks} for r in rows if r.subject != dropped]
