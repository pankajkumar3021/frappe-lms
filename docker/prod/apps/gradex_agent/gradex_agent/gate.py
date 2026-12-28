"""The only paths OpenClaw's user may reach. Runs on every request, before Frappe routes it."""

import frappe

from gradex_agent.install import AGENT_USER

PREFIX = "/api/method/gradex_agent.api."


def check() -> None:
	if frappe.session.user != AGENT_USER:
		return
	request = frappe.local.request
	# Frappe runs a `cmd` parameter whatever the path is, so its mere presence is refused.
	if request.method == "POST" and "cmd" not in frappe.form_dict and request.path in allowed_paths():
		return
	raise frappe.PermissionError


def allowed_paths() -> set[str]:
	"""Exact paths of the endpoints defined in api.py. What it imports does not count."""
	from gradex_agent import api

	return {
		PREFIX + name
		for name, value in vars(api).items()
		if callable(value)
		and getattr(value, "__module__", None) == api.__name__
		and value in frappe.whitelisted
	}
