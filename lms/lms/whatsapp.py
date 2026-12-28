# Copyright (c) 2026, FOSS United and Contributors
# For license information, please see license.txt

"""WhatsApp Cloud API sender for one-time passwords.

Credentials are read from site config, never from code:
    whatsapp_phone_number_id   the Business phone number ID
    whatsapp_access_token      a permanent system-user access token
    whatsapp_otp_template      the approved authentication template's name
    whatsapp_api_version       optional, defaults to v21.0
"""

import frappe
import requests
from frappe import _

GRAPH_URL = "https://graph.facebook.com/{version}/{phone_id}/messages"
DEFAULT_API_VERSION = "v21.0"
TIMEOUT_SECONDS = 10


def _config() -> dict:
	conf = frappe.conf
	values = {
		"phone_id": conf.get("whatsapp_phone_number_id"),
		"token": conf.get("whatsapp_access_token"),
		"template": conf.get("whatsapp_otp_template"),
		"version": conf.get("whatsapp_api_version") or DEFAULT_API_VERSION,
	}
	if not (values["phone_id"] and values["token"] and values["template"]):
		frappe.throw(
			_("WhatsApp OTP is not configured on this site."),
			frappe.ValidationError,
		)
	return values


def send_otp(mobile_e164: str, otp: str) -> None:
	"""Send an OTP to a +91XXXXXXXXXX number with the approved authentication template.

	The OTP is never logged. Raises a validation error if the provider refuses.
	"""
	config = _config()
	payload = {
		"messaging_product": "whatsapp",
		"recipient_type": "individual",
		"to": mobile_e164.lstrip("+"),
		"type": "template",
		"template": {
			"name": config["template"],
			"language": {"code": "en"},
			"components": [
				{"type": "body", "parameters": [{"type": "text", "text": otp}]},
			],
		},
	}
	url = GRAPH_URL.format(version=config["version"], phone_id=config["phone_id"])
	try:
		response = requests.post(
			url,
			json=payload,
			headers={"Authorization": f"Bearer {config['token']}"},
			timeout=TIMEOUT_SECONDS,
		)
	except requests.RequestException:
		frappe.log_error("WhatsApp OTP request failed", "WhatsApp OTP")
		frappe.throw(_("Could not send the OTP. Try again."), frappe.ValidationError)

	if response.status_code >= 400:
		# The provider error body can echo the request, so log only the status code.
		frappe.log_error(f"WhatsApp OTP refused with HTTP {response.status_code}", "WhatsApp OTP")
		frappe.throw(_("Could not send the OTP. Try again."), frappe.ValidationError)
