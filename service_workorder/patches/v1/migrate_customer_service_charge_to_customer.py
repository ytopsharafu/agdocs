from __future__ import annotations

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def execute():
    _ensure_customer_slab_field()
    _migrate_existing_links()
    _delete_legacy_client_script()
    _delete_legacy_doctype()


def _ensure_customer_slab_field():
    create_custom_fields(
        {
            "Customer": [
                {
                    "fieldname": "custom_service_charge_slab",
                    "label": "Service Charge Slab",
                    "fieldtype": "Link",
                    "options": "Service Charge Slab",
                    "insert_after": "default_price_list",
                }
            ]
        },
        update=True,
    )


def _migrate_existing_links():
    if not frappe.db.table_exists("tabCustomer Service Charge Link"):
        return

    rows = frappe.db.sql(
        """
        select customer, service_charge_slab
        from `tabCustomer Service Charge Link`
        where ifnull(enabled, 0) = 1
          and ifnull(customer, '') != ''
          and ifnull(service_charge_slab, '') != ''
        order by modified desc
        """,
        as_dict=True,
    )

    updated = set()
    for row in rows:
        customer = row.get("customer")
        slab = row.get("service_charge_slab")
        if not customer or not slab or customer in updated:
            continue
        frappe.db.set_value("Customer", customer, "custom_service_charge_slab", slab, update_modified=False)
        updated.add(customer)


def _delete_legacy_client_script():
    if frappe.db.exists("Client Script", "duplicate_cust_check_link"):
        frappe.delete_doc("Client Script", "duplicate_cust_check_link", ignore_permissions=True, force=True)


def _delete_legacy_doctype():
    if not frappe.db.exists("DocType", "Customer Service Charge Link"):
        return

    frappe.delete_doc("DocType", "Customer Service Charge Link", ignore_permissions=True, force=True)
