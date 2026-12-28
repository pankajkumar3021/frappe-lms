import frappe


def make_user(email: str) -> str:
	"""A Website User who is on Raven."""
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": email.split("@")[0],
				"user_type": "Website User",
				"send_welcome_email": 0,
				"roles": [{"role": "Raven User"}],
			}
		).insert(ignore_permissions=True)
	return email


def setup_settings(owner: str, team: list[str]) -> None:
	settings = frappe.get_single("Gradex Settings")
	settings.owner_user = owner
	settings.set("team", [{"user": user} for user in team])
	settings.save(ignore_permissions=True)


def make_batch(title: str, students: list[str], assignments: list[str] = ()) -> str:
	batch = frappe.get_doc(
		{
			"doctype": "LMS Batch",
			"title": title,
			"start_date": "2030-01-01",
			"end_date": "2030-12-31",
			"start_time": "10:00:00",
			"end_time": "11:00:00",
			"timezone": "Asia/Kolkata",
			"description": "Test",
			"batch_details": "Test",
			"instructors": [{"instructor": "Administrator"}],
			"assessment": [
				{"assessment_type": "LMS Assignment", "assessment_name": name} for name in assignments
			],
		}
	).insert(ignore_permissions=True)
	for student in students:
		frappe.get_doc({"doctype": "LMS Batch Enrollment", "batch": batch.name, "member": student}).insert(
			ignore_permissions=True
		)
	return batch.name
