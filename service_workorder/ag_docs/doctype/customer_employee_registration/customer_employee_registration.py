# Copyright (c) 2025, Mohamed Sharafudheen and contributors
# For license information, please see license.txt

import re

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint


class CustomerEmployeeRegistration(Document):
	def validate(self):
		self.ensure_uid_requirement()
		self.validate_uid_value()
		self.ensure_unique_identity_values()

	def ensure_uid_requirement(self):
		new_employee = frappe.utils.cint(self.get("new_employee"))
		if not new_employee and not self.uid_no:
			frappe.throw(
				_("UID No. is required unless the New Employee checkbox is enabled."),
				title=_("Missing UID")
			)

	def ensure_unique_identity_values(self):
		for field in ("uid_no", "passport_no", "eid_no"):
			if not self._has_column(field):
				continue

			value = (self.get(field) or "").strip()
			if not value:
				continue

			existing = frappe.db.get_value(
				"Customer Employee Registration",
				{
					field: value,
					"name": ["!=", self.name],
				},
			)
			if existing:
				label = frappe.get_meta(self.doctype).get_label(field) or field.replace("_", " ").title()
				frappe.throw(
					_("{0} already exists in {1}. Please provide a unique value.").format(
						label, frappe.bold(existing)
					)
				)

	def _has_column(self, fieldname):
		try:
			return frappe.db.has_column(self.doctype, fieldname)
		except Exception:
			return False

	def validate_uid_value(self):
		uid = (self.uid_no or "").strip()
		if not uid:
			return

		if not re.fullmatch(r"\d+", uid):
			frappe.throw(_("UID must contain digits only."), title=_("Invalid UID"))

		min_length, max_length = self._get_uid_limits()
		if len(uid) < min_length or len(uid) > max_length:
			frappe.throw(
				_("UID must be between {0} and {1} digits.").format(min_length, max_length),
				title=_("Invalid UID"),
			)

		if len(set(uid)) == 1:
			frappe.throw(_("UID cannot be the same digit repeated."), title=_("Invalid UID"))

		if self._is_sequential_digits(uid):
			frappe.throw(_("UID cannot be a sequential number."), title=_("Invalid UID"))

	def _get_uid_limits(self):
		try:
			settings = frappe.get_cached_doc("Docupoint Settings")
		except Exception:
			return 5, 15

		min_length = cint(settings.get("uid_min_length")) or 5
		max_length = cint(settings.get("uid_max_length")) or 15
		min_length = max(1, min_length)
		max_length = max(min_length, max_length)
		return min_length, max_length

	def _is_sequential_digits(self, value):
		digits = [int(ch) for ch in value]
		asc = all(digits[i] - digits[i - 1] == 1 for i in range(1, len(digits)))
		desc = all(digits[i - 1] - digits[i] == 1 for i in range(1, len(digits)))
		return asc or desc
