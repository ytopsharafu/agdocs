import frappe

from service_workorder.api import _compute_sr_totals


def execute():
    if not frappe.db.table_exists("Service Request"):
        return

    if frappe.db.table_exists("Service Request Item"):
        frappe.db.sql(
            """
            UPDATE `tabService Request Item`
            SET amount = COALESCE(qty, 0) * (COALESCE(gov_charge, 0) + COALESCE(service_charge, 0))
        """
        )

    names = frappe.db.get_all("Service Request", pluck="name")
    for name in names:
        doc = frappe.get_doc("Service Request", name)
        totals = _compute_sr_totals(doc)
        base_total = totals.base_total
        grand_total = totals.final_total or base_total

        updates = {}
        if doc.total_with_service_charge != base_total:
            updates["total_with_service_charge"] = base_total
        if doc.grand_total_with_service_charge != grand_total:
            updates["grand_total_with_service_charge"] = grand_total

        if updates:
            frappe.db.set_value("Service Request", name, updates, update_modified=False)
