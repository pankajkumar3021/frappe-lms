# Copyright (c) 2026, FOSS United and Contributors
# See license.txt

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from lms.lms import registration
from lms.lms.registration import (
	REG_OTP_MAX_ATTEMPTS,
	is_mobile_verified,
	send_registration_otp,
	verify_registration_otp,
)

MOBILE = "9876543210"
E164 = "+919876543210"


class TestRegistrationOtp(FrappeTestCase):
	def setUp(self):
		super().setUp()
		for key in (
			registration._otp_key(E164),
			registration._otp_cooldown_key(E164),
			registration._verified_key(E164),
		):
			frappe.cache.delete_value(key)

	def _send(self):
		with patch("lms.lms.whatsapp.send_otp") as sender:
			send_registration_otp(MOBILE)
		return sender.call_args.args[1]

	def test_send_stores_only_a_hash_and_sends_the_otp(self):
		with patch("lms.lms.whatsapp.send_otp") as sender:
			result = send_registration_otp(MOBILE)
		self.assertEqual(result["sent"], True)
		mobile, otp = sender.call_args.args
		self.assertEqual(mobile, E164)
		self.assertRegex(otp, r"^\d{6}$")
		record = frappe.cache.get_value(registration._otp_key(E164))
		self.assertNotIn(otp, str(record))

	def test_resend_inside_cooldown_is_refused(self):
		self._send()
		with patch("lms.lms.whatsapp.send_otp") as sender:
			with self.assertRaises(frappe.ValidationError):
				send_registration_otp(MOBILE)
		sender.assert_not_called()

	def test_correct_otp_verifies_the_mobile_and_clears_the_record(self):
		otp = self._send()
		self.assertFalse(is_mobile_verified(MOBILE))

		result = verify_registration_otp(MOBILE, otp)

		self.assertEqual(result["verified"], True)
		self.assertTrue(is_mobile_verified(MOBILE))
		self.assertFalse(frappe.cache.get_value(registration._otp_key(E164)))

	def test_wrong_otp_is_refused_and_counted(self):
		otp = self._send()
		wrong = "000000" if otp != "000000" else "111111"

		with self.assertRaises(frappe.ValidationError):
			verify_registration_otp(MOBILE, wrong)

		record = frappe.cache.get_value(registration._otp_key(E164))
		self.assertEqual(record["attempts"], 1)
		self.assertFalse(is_mobile_verified(MOBILE))

	def test_otp_locks_after_too_many_wrong_guesses(self):
		otp = self._send()
		wrong = "000000" if otp != "000000" else "111111"
		for _ in range(REG_OTP_MAX_ATTEMPTS):
			with self.assertRaises(frappe.ValidationError):
				verify_registration_otp(MOBILE, wrong)

		# Even the right code no longer works once locked.
		with self.assertRaises(frappe.ValidationError):
			verify_registration_otp(MOBILE, otp)
		self.assertFalse(is_mobile_verified(MOBILE))

	def test_verify_without_a_request_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			verify_registration_otp(MOBILE, "123456")

	def test_invalid_mobile_is_refused_before_sending(self):
		with patch("lms.lms.whatsapp.send_otp") as sender:
			with self.assertRaises(frappe.ValidationError):
				send_registration_otp("12345")
		sender.assert_not_called()

	def test_missing_whatsapp_config_is_a_clear_error(self):
		from lms.lms import whatsapp

		with patch.object(frappe, "conf", {}):
			with self.assertRaises(frappe.ValidationError):
				whatsapp.send_otp(E164, "123456")
