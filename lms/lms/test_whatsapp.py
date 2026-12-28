# Copyright (c) 2026, FOSS United and Contributors
# See license.txt

from unittest.mock import MagicMock, patch

import frappe
import requests
from frappe.tests.utils import FrappeTestCase

from lms.lms import whatsapp

CONF = {
	"whatsapp_phone_number_id": "123456789",
	"whatsapp_access_token": "test-token",
	"whatsapp_otp_template": "gradex_otp",
}


class TestWhatsAppSender(FrappeTestCase):
	def _response(self, status):
		response = MagicMock()
		response.status_code = status
		return response

	def test_posts_the_authentication_template_to_the_cloud_api(self):
		with (
			patch.object(frappe, "conf", CONF),
			patch("lms.lms.whatsapp.requests.post", return_value=self._response(200)) as post,
		):
			whatsapp.send_otp("+919876543210", "482913")

		url = post.call_args.args[0]
		self.assertEqual(url, "https://graph.facebook.com/v21.0/123456789/messages")
		self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer test-token")
		body = post.call_args.kwargs["json"]
		self.assertEqual(body["to"], "919876543210")
		self.assertEqual(body["template"]["name"], "gradex_otp")
		self.assertEqual(body["template"]["components"][0]["parameters"][0]["text"], "482913")

	def test_provider_refusal_raises_without_leaking_the_otp(self):
		with (
			patch.object(frappe, "conf", CONF),
			patch("lms.lms.whatsapp.requests.post", return_value=self._response(400)),
			patch("lms.lms.whatsapp.frappe.log_error") as log_error,
		):
			with self.assertRaises(frappe.ValidationError):
				whatsapp.send_otp("+919876543210", "482913")

		logged = " ".join(str(c) for c in log_error.call_args_list)
		self.assertNotIn("482913", logged)

	def test_network_error_raises_a_validation_error(self):
		with (
			patch.object(frappe, "conf", CONF),
			patch("lms.lms.whatsapp.requests.post", side_effect=requests.ConnectionError),
			patch("lms.lms.whatsapp.frappe.log_error"),
		):
			with self.assertRaises(frappe.ValidationError):
				whatsapp.send_otp("+919876543210", "482913")
