import frappe

from lms.lms.exam_split import class_from_title, seed_exam_split


def execute():
	frappe.reload_doc("lms", "doctype", "lms_exam_split")
	frappe.reload_doc("lms", "doctype", "lms_batch")
	seed_exam_split()
	for batch in frappe.get_all("LMS Batch", fields=["name", "title", "class_level", "stream"]):
		class_level, stream = class_from_title(batch.title)
		if class_level and not batch.class_level and not batch.stream:
			frappe.db.set_value(
				"LMS Batch", batch.name, {"class_level": class_level, "stream": stream}, update_modified=False
			)
