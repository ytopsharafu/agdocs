import frappe

from service_workorder.api import get_effective_service_charge_slab


def execute():
    if not frappe.db.table_exists("Service Request"):
        return
    if not frappe.db.has_column("Service Request", "service_charge_slab"):
        return

    rows = frappe.get_all(
        "Service Request",
        fields=["name", "customer", "company", "service_charge_slab"],
        filters={"docstatus": ("<", 2)},
        limit_page_length=0,
    )

    for row in rows:
        if row.get("service_charge_slab"):
            continue
        if not row.get("customer"):
            continue

        slab = get_effective_service_charge_slab(
            customer=row.get("customer"),
            company=row.get("company"),
        )
        if not slab:
            continue

        frappe.db.set_value(
            "Service Request",
            row["name"],
            "service_charge_slab",
            slab,
            update_modified=False,
        )
