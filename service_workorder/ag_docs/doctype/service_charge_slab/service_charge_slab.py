# Copyright (c) 2025, Mohamed Sharafudheen and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class ServiceChargeSlab(Document):
    def validate(self):
        self._validate_single_default_per_company()

    def _validate_single_default_per_company(self):
        if not frappe.utils.cint(self.is_default):
            return

        company = self.company or ""
        existing = frappe.db.get_value(
            "Service Charge Slab",
            {
                "name": ("!=", self.name),
                "is_default": 1,
                "company": company,
            },
            "name",
        )
        if existing:
            label = company or _("No Company")
            frappe.throw(
                _("Default Service Charge Slab already exists for {0}: {1}").format(
                    label, existing
                )
            )


@frappe.whitelist()
def set_default_service_charge_slab(name):
    doc = frappe.get_doc("Service Charge Slab", name)
    doc.check_permission("write")

    company = doc.company or ""

    frappe.db.set_value(
        "Service Charge Slab",
        {"name": ("!=", doc.name), "company": company, "is_default": 1},
        "is_default",
        0,
        update_modified=False,
    )

    frappe.db.set_value(
        "Service Charge Slab",
        doc.name,
        {"is_default": 1, "enabled": 1},
    )

    label = company or _("No Company")
    frappe.msgprint(
        _("Default Service Charge Slab for {0} is now {1}.").format(label, doc.name),
        alert=True,
    )

    return {"name": doc.name, "company": company, "is_default": 1}
